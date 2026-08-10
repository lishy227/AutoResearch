"""B 组论文流水线应用服务。"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from autolib.arxiv_downloader import download_paper
from autolib.project_sync import sync_main_tex


logger = logging.getLogger("autoresearch")

from .core import ArtifactStore, EntryMode, IntakeService, PaperRequest, RunEvent, RunStatus, Stage, StateMachine
from .core.bootstrap import bootstrap_run
from .figures import FigureError, FigureRenderer, validate_materialized_figures
from .materializer import PaperMaterializer
from .providers import LLMProvider
from .retrieval import AcademicRetriever, RetrievalError
from .runtime import RunContext, SkillResult, SkillRuntime, SkillStatus, ValidationIssue
from .runtime.registry import SkillRegistry
from .runtime.tools import AutolibToolRegistry
from .scheduler import AgentScheduler, SkillTask
from .validators import build_default_validators


ProgressFn = Callable[[str, str, int], None]
CompileFn = Callable[[Path], bool | dict[str, Any]]


class BAgentService:
    SOURCE_VERIFICATION_BATCH_SIZE = 5
    SECTION_DRAFT_MAX_ATTEMPTS = 3
    EVIDENCE_SYNTHESIS_BATCH_SIZE = 12

    def __init__(
        self,
        paper_dir: str | Path,
        provider: LLMProvider,
        *,
        progress: ProgressFn | None = None,
        run_id: str | None = None,
        auto_approve: bool | None = None,
        compile_fn: CompileFn | None = None,
        academic_retriever: AcademicRetriever | None = None,
        checkpoint_action: str | None = None,
        checkpoint_feedback: str | None = None,
        checkpoint_target_stage: Stage | None = None,
        checkpoint_signal=None,
    ):
        self.paper_dir = Path(paper_dir).resolve()
        self.provider = provider
        self.progress = progress
        request_path = self.paper_dir / "B" / "request.json"
        if run_id is not None:
            saved_request = self.paper_dir / "B" / "runs" / run_id / "request.json"
            if saved_request.exists():
                request_path = saved_request
        self.request = PaperRequest.model_validate_json(
            request_path.read_text(encoding="utf-8")
        )
        self.run_id = run_id
        self.auto_approve = self.request.auto_approve if auto_approve is None else auto_approve
        self.compile_fn = compile_fn
        self.academic_retriever = academic_retriever
        self.checkpoint_action = checkpoint_action
        self.checkpoint_feedback = checkpoint_feedback
        self.checkpoint_target_stage = checkpoint_target_stage
        self.checkpoint_signal = checkpoint_signal
        self.store = ArtifactStore(self.paper_dir)
        self.registry = SkillRegistry(Path(__file__).parent / "skills")
        self.runtime = SkillRuntime(
            self.registry, provider, self.store, build_default_validators(),
            tool_registry_factory=lambda run_id: AutolibToolRegistry(self.store, run_id),
        )
        self.scheduler = AgentScheduler(self.runtime)
        self.review_reports: list[dict[str, Any]] = []

    async def run(self) -> dict[str, Any]:
        if self.run_id is None:
            self.run_id = datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%S%fZ")
        if not self.store.run_dir(self.run_id).exists():
            bootstrap = bootstrap_run(self.paper_dir, self.run_id)
            if bootstrap["status"] == RunStatus.BLOCKED_BY_MATERIALS.value:
                return bootstrap
        seed_marker = self.store.run_dir(self.run_id) / ".entry_seeded"
        if not seed_marker.exists():
            seed_error = self._seed_entry_artifacts()
            if seed_error:
                machine = StateMachine(self.store, self.run_id)
                machine.block_by_materials([seed_error], "入口材料无法转换")
                return {"status": "blocked_by_materials", "run_id": self.run_id, "reason": seed_error}
            seed_marker.write_text("ok\n", encoding="utf-8")
        machine = StateMachine(self.store, self.run_id)
        self._recover_interrupted_state(machine)
        self._apply_checkpoint_action(machine)
        self._notify("init", f"运行 {self.run_id} 已初始化", 1)

        while True:
            state = machine.state
            if state.status == RunStatus.COMPLETED:
                return self._success_result()
            if state.status == RunStatus.WAITING_HUMAN_APPROVAL:
                if not self.auto_approve:
                    # 有信号 → 等而不退出，asyncio 任务保持存活，SSE 不中断
                    if self.checkpoint_signal is not None:
                        await self.checkpoint_signal.wait()
                        self.checkpoint_signal.clear()
                        # 被唤醒后重新加载状态（API 已修改）
                        machine = StateMachine(self.store, self.run_id)
                        continue
                    return self._checkpoint_result(state)
                machine.approve()
                continue
            if state.status in {RunStatus.BLOCKED_BY_MATERIALS, RunStatus.FAILED, RunStatus.PAUSED}:
                return {"status": state.status.value, "run_id": self.run_id, "stage": state.current_stage.value, "reason": state.blocked_reason}
            result = await self._run_stage(machine, state.current_stage)
            if result is not None:
                return result

    async def _run_stage(self, machine: StateMachine, stage: Stage) -> dict[str, Any] | None:
        state = machine.start_stage()
        self._notify(stage.value.lower(), f"执行 {stage.value}", self._percent(stage))
        if stage == Stage.INTAKE:
            machine.begin_validation()
            machine.pass_stage()
            return None

        results = await self._execute_stage(stage)
        failed = next((item for item in results if item.status != SkillStatus.PASSED), None)
        if failed:
            if failed.status == SkillStatus.BLOCKED:
                machine.block_by_materials([issue.message for issue in failed.issues], "技能输入或能力不足")
            else:
                machine.fail_stage("; ".join(issue.message for issue in failed.issues) or "技能执行失败")
            return {"status": machine.state.status.value, "run_id": self.run_id, "stage": stage.value, "issues": [item.model_dump(mode="json") for item in failed.issues]}

        machine.begin_validation()
        if stage == Stage.RE_REVIEW and results[-1].output.get("verdict") == "blocked_by_materials":
            blocked_items = [
                item for item in results[-1].output.get("item_checks", [])
                if item.get("status") == "blocked_by_materials"
            ]
            missing = [item.get("item_id", "unknown-material") for item in blocked_items]
            machine.block_by_materials(missing, "复审确认仍缺少完成必修项所需的真实材料")
            return {
                "status": RunStatus.BLOCKED_BY_MATERIALS.value,
                "run_id": self.run_id,
                "stage": stage.value,
                "missing_materials": [
                    {"item_id": item.get("item_id"), "evidence": item.get("evidence", "")}
                    for item in blocked_items
                ],
            }
        gate = self._stage_gate(stage, results)
        if gate:
            machine.fail_stage(gate)
            if stage == Stage.FINAL_AUDIT and getattr(self, "_last_compile_report", {}).get("error_kind") == "toolchain_unavailable":
                return {
                    "status": "failed",
                    "run_id": self.run_id,
                    "stage": stage.value,
                    "reason": gate,
                    "compile_report": self._last_compile_report,
                }
            if stage in {Stage.RE_REVIEW, Stage.FINAL_AUDIT} and machine.state.revision_round < self.request.max_revision_rounds:
                target = self._rereview_rerun_stage(results[-1].output) if stage == Stage.RE_REVIEW else Stage.REVISION
                # Store failure context so downstream stages know why they are retrying.
                self._last_failure_context = {
                    "failed_stage": stage.value,
                    "reason": gate,
                    "revision_round": machine.state.revision_round,
                    "max_revision_rounds": self.request.max_revision_rounds,
                    "compile_error": (
                        getattr(self, "_last_compile_report", {}).get("error_kind")
                        if getattr(self, "_last_compile_report", {}).get("status") == "error"
                        else None
                    ),
                    "open_issues": results[-1].output.get("open_issues", []),
                }
                machine.retry(target)
                return None
            return {"status": "failed", "run_id": self.run_id, "stage": stage.value, "reason": gate}

        materialized_root: Path | None = None
        if stage == Stage.DRAFTING:
            materialized_root = PaperMaterializer(self.store, self.run_id).write_draft(results[-1].output)
            sync_main_tex(materialized_root)
        if stage == Stage.REVISION:
            state = machine.state
            state.revision_round += 1
            self.store.save_state(state)
            materialized_root = self._materialize_revision_via_docgraph(results[-1].output["paper"])
        if materialized_root is not None:
            asset_issues = validate_materialized_figures(materialized_root)
            if asset_issues:
                machine.fail_stage("; ".join(asset_issues))
                return {
                    "status": "failed", "run_id": self.run_id, "stage": stage.value,
                    "issues": [
                        {"validator": "resource-integrity", "message": message, "path": ""}
                        for message in asset_issues
                    ],
                }
        if stage == Stage.HANDOFF_TO_C:
            self._materialize_handoff(results[-1].output)
        machine.pass_stage()
        if machine.state.status == RunStatus.WAITING_HUMAN_APPROVAL:
            self._save_checkpoint(machine.state, results)
        return None

    def _apply_checkpoint_action(self, machine: StateMachine) -> None:
        if not self.checkpoint_action:
            return
        if machine.state.status != RunStatus.WAITING_HUMAN_APPROVAL:
            raise ValueError("当前运行没有等待处理的人工检查点")
        if self.checkpoint_action == "approve":
            machine.approve(self.checkpoint_feedback)
            return
        if self.checkpoint_action == "reject":
            target = self.checkpoint_target_stage or machine.state.current_stage
            machine.reject(target, self.checkpoint_feedback or "")
            return
        if self.checkpoint_action == "pause":
            # Waiting itself is a durable pause; preserve the checkpoint and
            # record the user's intent without discarding pending_next_stage.
            self.store.append_event(
                RunEvent(
                    event_type="human_checkpoint_deferred",
                    run_id=self.run_id,
                    stage=machine.state.current_stage,
                    status=machine.state.status,
                    details={"feedback": self.checkpoint_feedback},
                )
            )
            return
        raise ValueError(f"未知 checkpoint_action: {self.checkpoint_action}")

    def _save_checkpoint(self, state, results: list[SkillResult]) -> None:
        artifacts = {
            name: version
            for name, version in state.artifact_versions.items()
        }
        payload = {
            "stage": state.current_stage.value,
            "next_stage": state.pending_next_stage.value if state.pending_next_stage else None,
            "status": state.status.value,
            "deliverables": artifacts,
            "quality_summary": [
                {"skill_id": item.skill_id, "status": item.status.value, "issues": len(item.issues)}
                for item in results
            ],
            "allowed_actions": ["approve", "reject", "pause"],
            "reject_requires": ["target_stage", "feedback"],
        }
        self.store.save_artifact(self.run_id, "human_checkpoint", payload)

    def _checkpoint_result(self, state) -> dict[str, Any]:
        try:
            checkpoint = self._artifact("human_checkpoint")
        except FileNotFoundError:
            checkpoint = {
                "stage": state.current_stage.value,
                "next_stage": state.pending_next_stage.value if state.pending_next_stage else None,
                "deliverables": dict(state.artifact_versions),
                "allowed_actions": ["approve", "reject", "pause"],
            }
        return {
            "status": RunStatus.WAITING_HUMAN_APPROVAL.value,
            "run_id": self.run_id,
            "stage": state.current_stage.value,
            "checkpoint": checkpoint,
        }

    async def _execute_stage(self, stage: Stage) -> list[SkillResult]:
        if stage == Stage.RESEARCH_FRAMING:
            return [await self._execute("clarify-research-question", stage, self._framing_inputs())]
        if stage == Stage.EVIDENCE_COLLECTION:
            if self.request.entry_mode == EntryMode.FROM_LITERATURE:
                provided = self._artifact("literature_search")
                if self.academic_retriever is not None:
                    enriched = await self.academic_retriever.verify_candidates(provided["candidates"])
                    provided = {
                        **provided,
                        "candidates": [item.model_dump(mode="json") for item in enriched],
                    }
                    await self._cache_pdfs_for_candidates(provided["candidates"])
                    self.store.save_artifact(self.run_id, "literature_search", provided)
                search = SkillResult(
                    skill_id="provided-literature",
                    status=SkillStatus.PASSED,
                    output=provided,
                )
                verify = await self._verify_sources_batched(search.output, stage)
                return [search, verify]
            if self.academic_retriever is not None and self.request.allow_web_search:
                plan: SkillResult | None = None
                # 重试时复用已有的文献搜索结果，避免学术 API 限流导致候选不足
                cached = self._artifact("literature_search") if self._retry_count(stage) > 1 else None
                if cached and cached.get("candidates"):
                    search = SkillResult(
                        skill_id="academic-retrieval",
                        status=SkillStatus.PASSED,
                        output=cached,
                    )
                else:
                    plan = await self._execute("plan-literature-search", stage, self._search_inputs())
                    if plan.status != SkillStatus.PASSED:
                        return [plan]
                    search = await self._retrieve_literature(plan.output, stage)
                    if search.status != SkillStatus.PASSED:
                        return [plan, search]
                verify = await self._verify_sources_batched(search.output, stage)
                return [plan, search, verify] if plan is not None else [search, verify]
            search = await self._execute("search-literature", stage, self._search_inputs())
            if search.status != SkillStatus.PASSED:
                return [search]
            verify = await self._verify_sources_batched(search.output, stage)
            return [search, verify]
        if stage == Stage.EVIDENCE_SYNTHESIS:
            return [await self._synthesize_evidence_batched(stage)]
        if stage == Stage.PAPER_PLANNING:
            plan = await self._execute("plan-paper", stage, self._planning_inputs(), persist_artifact=False)
            if plan.status != SkillStatus.PASSED:
                return [plan]
            if not plan.output.get("figure_plan"):
                empty_specs = {"figures": [], "skipped_figures": []}
                self.store.save_artifact(self.run_id, "paper_plan", plan.output)
                self.store.save_artifact(self.run_id, "figure_specs", empty_specs)
                self.store.save_artifact(self.run_id, "figure_assets", {"assets": []})
                return [plan]
            figures = await self._execute("render-figures", stage, self._figure_inputs(plan.output), persist_artifact=False)
            if figures.status != SkillStatus.PASSED:
                return [plan, figures]
            try:
                assets = FigureRenderer().render_all(
                    figures.output,
                    self.store.run_dir(self.run_id) / "figure_assets",
                )
            except FigureError as exc:
                skipped = {
                    "figures": [],
                    "skipped_figures": [
                        {
                            "figure_id": item.get("figure_id", f"figure-{index}"),
                            "reason": str(exc),
                        }
                        for index, item in enumerate(figures.output.get("figures", []), start=1)
                    ],
                }
                self.store.save_artifact(self.run_id, "paper_plan", plan.output)
                self.store.save_artifact(self.run_id, "figure_specs", skipped)
                self.store.save_artifact(self.run_id, "figure_assets", {"assets": []})
                return [plan]
            self.store.save_artifact(self.run_id, "paper_plan", plan.output)
            self.store.save_artifact(self.run_id, "figure_specs", figures.output)
            self.store.save_artifact(self.run_id, "figure_assets", assets)
            return [plan, figures]
        if stage == Stage.DRAFTING:
            return [await self._draft_sections(stage)]
        if stage == Stage.INTEGRITY_AUDIT:
            # Re-apply deterministic draft invariants when resuming an older
            # run. This repairs structural omissions without another drafting
            # model call and ensures downstream stages read the repaired copy.
            draft = self._artifact("paper_draft")
            normalized = self.runtime._normalize_output(
                "write-sections", draft, self._drafting_inputs()
            )
            if normalized != draft:
                self.store.save_artifact(self.run_id, "paper_draft", normalized)
            return [await self._execute("audit-integrity", stage, self._audit_inputs())]
        if stage == Stage.REVIEW:
            roles = ("methodology", "evidence", "domain", "writing_structure", "devils_advocate")
            tasks = [
                SkillTask(task_id=f"review-{role}", skill_id="review-paper", inputs=self._review_inputs(role), context=self._context(stage), max_attempts=2)
                for role in roles
            ]
            scheduled = await self.scheduler.run_parallel(tasks)
            reviews = [scheduled.tasks[task.task_id].result for task in tasks]
            if any(item.status != SkillStatus.PASSED for item in reviews):
                return reviews
            self.review_reports = [item.output for item in reviews]
            roadmap = await self._execute("plan-revision", stage, self._revision_plan_inputs())
            return [*reviews, roadmap]
        if stage == Stage.REVISION:
            return [await self._revise_items(stage)]
        if stage == Stage.RE_REVIEW:
            return [await self._execute("rereview-paper", stage, self._rereview_inputs())]
        if stage == Stage.FINAL_AUDIT:
            return [await self._execute("final-audit", stage, self._final_audit_inputs())]
        if stage == Stage.HANDOFF_TO_C:
            return [await self._execute("handoff-to-c", stage, self._handoff_inputs())]
        raise ValueError(f"未实现阶段: {stage.value}")

    async def _retrieve_literature(self, plan: dict[str, Any], stage: Stage) -> SkillResult:
        """执行模型给出的计划；只有此方法可以产生真实检索候选。"""
        try:
            result = await self.academic_retriever.retrieve(
                plan,
                self.request.ref_count,
                plan.get("year_from"),
                plan.get("year_to"),
            )
        except RetrievalError as exc:
            return SkillResult(
                skill_id="academic-retrieval",
                status=SkillStatus.FAILED,
                issues=[ValidationIssue(validator="retrieval", message=str(exc))],
            )
        output = result.skill_output()
        validator = self.runtime.validators.load("search-results-integrity")
        messages = validator(self._search_inputs(), output, self._context(stage))
        if messages:
            return SkillResult(
                skill_id="academic-retrieval",
                status=SkillStatus.FAILED,
                output=output,
                issues=[ValidationIssue(validator="search-results-integrity", message=item) for item in messages],
            )
        self.store.save_artifact(self.run_id, "academic_retrieval_provenance", result.model_dump(mode="json"))
        await self._cache_pdfs_for_candidates(output["candidates"])
        path = self.store.save_artifact(self.run_id, "literature_search", output)
        return SkillResult(skill_id="academic-retrieval", status=SkillStatus.PASSED, output=output, artifact_path=path)

    async def _cache_pdfs_for_candidates(self, candidates: list[dict]) -> None:
        """对每个有 arxiv_id 的候选文献并行下载 PDF 到本地缓存。"""
        import asyncio

        async def _download_one(candidate: dict) -> None:
            arxiv_id = candidate.get("arxiv_id")
            if not arxiv_id:
                return
            try:
                result = await asyncio.to_thread(download_paper, str(arxiv_id))
                if result.get("cache_path"):
                    candidate["local_cache_path"] = result["cache_path"]
            except Exception:
                pass

        tasks = [_download_one(c) for c in candidates]
        if tasks:
            await asyncio.gather(*tasks)

    async def _verify_sources_batched(self, search: dict[str, Any], stage: Stage) -> SkillResult:
        """Verify candidates in small model calls, then validate one merged result."""
        candidates = self._verification_candidates(search)
        batches = [
            candidates[index:index + self.SOURCE_VERIFICATION_BATCH_SIZE]
            for index in range(0, len(candidates), self.SOURCE_VERIFICATION_BATCH_SIZE)
        ]
        results: list[SkillResult] = []
        for idx, batch in enumerate(batches):
            if self.progress:
                self.progress(
                    stage.value,
                    f"验证文献来源 ({idx + 1}/{len(batches)})",
                    25 + int((idx / len(batches)) * 10),
                )
            batch_results = await self._execute_verification_batch(batch, stage)
            failed = next((item for item in batch_results if item.status != SkillStatus.PASSED), None)
            if failed is not None:
                return failed
            results.extend(batch_results)

        sources = [source for result in results for source in result.output["sources"]]
        citation_keys: dict[str, str] = {}
        used: set[str] = set()
        for result in results:
            for source_id, base_key in result.output["citation_keys"].items():
                key = base_key
                suffix = 2
                while key.casefold() in used:
                    key = f"{base_key}_{suffix}"
                    suffix += 1
                used.add(key.casefold())
                citation_keys[source_id] = key
        verified_count = sum(item["verification_status"] == "verified" for item in sources)
        output = {
            "sources": sources,
            "citation_keys": citation_keys,
            "verification_summary": {
                "verified_count": verified_count,
                "unverified_count": len(sources) - verified_count,
            },
        }
        validator = self.runtime.validators.load("source-verification-integrity")
        messages = validator(self._verify_inputs(search), output, self._context(stage))
        if messages:
            return SkillResult(
                skill_id="verify-sources",
                status=SkillStatus.FAILED,
                output=output,
                issues=[ValidationIssue(validator="source-verification-integrity", message=item) for item in messages],
            )
        path = self.store.save_artifact(self.run_id, "bibliography", output)
        return SkillResult(
            skill_id="verify-sources",
            status=SkillStatus.PASSED,
            output=output,
            artifact_path=path,
            call_id=results[-1].call_id if results else None,
        )

    async def _execute_verification_batch(
        self,
        candidates: list[dict[str, Any]],
        stage: Stage,
    ) -> list[SkillResult]:
        """Retry a failed provider batch at smaller granularity."""
        inputs = {
            "candidates": candidates,
            "research_question": self._artifact("research_brief")["research_question"],
            # Enforce the global minimum after all batches are merged.
            "minimum_verified_sources": 1,
        }
        result = await self.runtime.execute(
            "verify-sources",
            inputs,
            self._context(stage, {"defer_minimum_verified_sources": True}),
        )
        provider_failure = any(issue.validator == "provider" for issue in result.issues)
        if result.status == SkillStatus.PASSED or not provider_failure or len(candidates) <= 1:
            return [result]
        midpoint = len(candidates) // 2
        left = await self._execute_verification_batch(candidates[:midpoint], stage)
        if any(item.status != SkillStatus.PASSED for item in left):
            return left
        right = await self._execute_verification_batch(candidates[midpoint:], stage)
        return [*left, *right]

    def _verification_candidates(self, search: dict[str, Any]) -> list[dict[str, Any]]:
        """Restore deterministic retrieval provenance for source verification."""
        public_candidates = search["candidates"]
        try:
            provenance = self.store.load_artifact(self.run_id, "academic_retrieval_provenance")
        except FileNotFoundError:
            return public_candidates
        detailed = {
            item.get("source_id"): item
            for item in provenance.get("candidates", [])
            if isinstance(item, dict) and item.get("source_id")
        }
        candidates: list[dict[str, Any]] = []
        for public in public_candidates:
            candidate = dict(detailed.get(public.get("source_id"), public))
            abstract = candidate.get("abstract")
            if isinstance(abstract, str) and len(abstract) > 2000:
                candidate["abstract"] = abstract[:2000] + "…"
            candidates.append(candidate)
        return candidates

    async def _execute(
        self,
        skill_id: str,
        stage: Stage,
        inputs: dict[str, Any],
        *,
        persist_artifact: bool = True,
    ) -> SkillResult:
        return await self.runtime.execute(
            skill_id,
            inputs,
            self._context(stage),
            persist_artifact=persist_artifact,
        )

    async def _draft_sections(self, stage: Stage) -> SkillResult:
        """Draft one section per model call, then validate one merged paper."""
        full_inputs = self._drafting_inputs()
        plan = full_inputs["paper_plan"]
        results: list[SkillResult] = []
        merged_sections: list[dict[str, Any]] = []
        manifests: list[dict[str, Any]] = []
        for contract in plan["sections"]:
            inputs = self._section_drafting_inputs(full_inputs, contract)
            result: SkillResult | None = None
            for attempt in range(1, self.SECTION_DRAFT_MAX_ATTEMPTS + 1):
                result = await self.runtime.execute(
                    "write-sections", inputs,
                    self._context(stage, {"partial_draft": True, "section_attempt": attempt}),
                )
                if result.status == SkillStatus.PASSED or attempt == self.SECTION_DRAFT_MAX_ATTEMPTS:
                    break
                if not result.output or not result.issues:
                    break
                inputs = {
                    **inputs,
                    "draft_revision": {
                        "attempt": attempt + 1,
                        "validation_feedback": [issue.message for issue in result.issues],
                        "previous_sections": result.output.get("sections", []),
                    },
                }
            assert result is not None
            if result.status != SkillStatus.PASSED:
                return result
            matches = [
                section for section in result.output["sections"]
                if section["section_id"] == contract["section_id"]
            ]
            if len(matches) != 1:
                return SkillResult(
                    skill_id="write-sections",
                    status=SkillStatus.FAILED,
                    output=result.output,
                    issues=[ValidationIssue(
                        validator="draft-merge",
                        message=f"{contract['section_id']} 必须且只能返回一个对应章节",
                    )],
                    call_id=result.call_id,
                )
            merged_sections.append(matches[0])
            manifests.append(result.output["manifest"])
            results.append(result)

        title = str(plan["title"]).replace("{", "").replace("}", "")
        preamble = "\\documentclass{article}\n"
        if self.request.language.lower().startswith("zh"):
            preamble += "\\usepackage[UTF8]{ctex}\n"
        inputs_tex = "\n".join(
            f"\\input{{{section['filename'][:-4]}}}" for section in merged_sections
        )
        merged = {
            "main_tex": (
                preamble
                + "\\begin{document}\n"
                + f"\\title{{{title}}}\n\\maketitle\n"
                + inputs_tex
                + "\n\\end{document}"
            ),
            "sections": merged_sections,
            "refs_bib": "",
            "manifest": {
                "emitted_claim_ids": self._ordered_union(manifests, "emitted_claim_ids"),
                "used_source_ids": self._ordered_union(manifests, "used_source_ids"),
                "used_experiment_ids": self._ordered_union(manifests, "used_experiment_ids"),
                "figures": self._ordered_union(manifests, "figures"),
                "numeric_claims": [item for manifest in manifests for item in manifest["numeric_claims"]],
                "unresolved_gaps": self._ordered_union(manifests, "unresolved_gaps"),
            },
        }
        merged = self.runtime._normalize_output("write-sections", merged, full_inputs)
        skill = self.registry.load("write-sections")
        issues = self.runtime._schema_issues(skill.output_schema, merged, "output_schema")
        if not issues:
            issues = await self.runtime._run_validators(
                skill.manifest.validators, full_inputs, merged, self._context(stage)
            )
        if issues:
            return SkillResult(
                skill_id="write-sections",
                status=SkillStatus.FAILED,
                output=merged,
                issues=issues,
                call_id=results[-1].call_id if results else None,
            )
        path = self.store.save_artifact(self.run_id, skill.manifest.artifact_name, merged)
        return SkillResult(
            skill_id="write-sections",
            status=SkillStatus.PASSED,
            output=merged,
            artifact_path=path,
            call_id=results[-1].call_id if results else None,
        )

    async def _revise_items(self, stage: Stage) -> SkillResult:
        """Revise one roadmap item per model call to stay within output limits."""
        full_inputs = self._revision_inputs()
        roadmap = full_inputs["revision_roadmap"]
        items = roadmap.get("items", [])
        if not items:
            # 无修订项时修订稿即草稿原样，但仍需落盘 revised_paper 产物，
            # 否则 RE_REVIEW / 章节接口读取该产物会失败。
            output = {
                "paper": full_inputs["paper"],
                "revision_log": [],
                "responses": [],
            }
            path = self.store.save_artifact(self.run_id, "revised_paper", output)
            return SkillResult(
                skill_id="revise-paper",
                status=SkillStatus.PASSED,
                output=output,
                artifact_path=path,
            )

        cumulative_paper = full_inputs["paper"]
        all_logs: list[dict] = []
        all_responses: list[dict] = []

        for item in items:
            sub_roadmap = {**roadmap, "items": [item]}
            inputs = {
                **full_inputs,
                "paper": cumulative_paper,
                "revision_roadmap": sub_roadmap,
            }
            result: SkillResult | None = None
            max_attempts = 2
            for attempt in range(1, max_attempts + 1):
                result = await self.runtime.execute(
                    "revise-paper", inputs,
                    self._context(stage, {"single_item": item["item_id"], "item_attempt": attempt}),
                    persist_artifact=False,
                )
                if result.status == SkillStatus.PASSED or attempt == max_attempts:
                    break
                if not result.output or not result.issues:
                    break
                # Feed validation feedback back for retry
                inputs = {
                    **inputs,
                    "validation_feedback": [issue.message for issue in result.issues],
                }

            assert result is not None
            if result.status != SkillStatus.PASSED:
                return result

            # 单条修订只需返回改动的章节；按 section_id 补丁进累积全文，避免每次
            # 都让模型重吐整篇论文（长论文会超输出上限被截断）。
            cumulative_paper = self._merge_revised_paper(
                cumulative_paper, result.output.get("paper", {})
            )
            all_logs.extend(result.output.get("revision_log", []))
            all_responses.extend(result.output.get("responses", []))

        merged = {
            "paper": cumulative_paper,
            "revision_log": all_logs,
            "responses": all_responses,
        }

        skill = self.registry.load("revise-paper")
        issues = self.runtime._schema_issues(skill.output_schema, merged, "output_schema")
        if not issues:
            issues = await self.runtime._run_validators(
                skill.manifest.validators, full_inputs, merged, self._context(stage),
            )
        if issues:
            return SkillResult(
                skill_id="revise-paper",
                status=SkillStatus.FAILED,
                output=merged,
                issues=issues,
            )

        path = self.store.save_artifact(self.run_id, skill.manifest.artifact_name, merged)
        return SkillResult(
            skill_id="revise-paper",
            status=SkillStatus.PASSED,
            output=merged,
            artifact_path=path,
        )

    @staticmethod
    def _merge_revised_paper(base: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
        """把单条修订返回的（可能只含改动章节的）paper 补丁合并进累积全文。

        - `sections`：按 `section_id` 覆盖，未返回的保持原样，新增的追加；
          若模型仍返回了整篇（旧行为），等价于整体替换，向后兼容。
        - 其它字段（main_tex/refs_bib/bibliography_bib/manifest）：仅当 delta
          明确提供了非空值时才覆盖，否则沿用累积全文，避免丢失。
        """
        if not isinstance(delta, dict):
            return base
        merged = {**base}
        base_sections = list(base.get("sections", []))
        index_by_id = {
            section.get("section_id"): position
            for position, section in enumerate(base_sections)
            if section.get("section_id")
        }
        for section in (delta.get("sections") or []):
            section_id = section.get("section_id")
            if section_id in index_by_id:
                base_sections[index_by_id[section_id]] = section
            else:
                base_sections.append(section)
                if section_id:
                    index_by_id[section_id] = len(base_sections) - 1
        merged["sections"] = base_sections
        for key in ("main_tex", "refs_bib", "bibliography_bib", "manifest"):
            if delta.get(key):
                merged[key] = delta[key]
        return merged

    def _materialize_revision_via_docgraph(self, paper: dict[str, Any]) -> Path:
        """通过 DocGraph 将修订结果靶向写回存量文件。

        对 paper dict 中每个 section，调 graph.update_section() 写回对应的
        .tex 文件，最后调 graph.sync_project() 确保 main.tex input 列表与
        sections/ 目录一致。

        初稿阶段的 PaperMaterializer.write_draft() 保留不动（全量写），
        此方法专供 REVISION 阶段使用（靶向补丁）。
        """
        from autolib.latex_parser import LatexParser
        from autolib.doc_graph import DocGraph

        run_dir = self.store.run_dir(self.run_id)
        root = run_dir / ("revised_files" if (run_dir / "revised_files").exists() else "paper_files")
        main_tex_path = root / "main.tex"

        if not main_tex_path.exists():
            logger.warning("没有存量文件可做靶向修订，降级为全量 write_draft")
            return PaperMaterializer(self.store, self.run_id).write_draft(paper, "revised_files")

        try:
            ast = LatexParser().parse_project(main_tex_path)
        except Exception as exc:
            logger.warning(f"LatexParser 解析失败，降级为全量 write_draft: {exc}")
            return PaperMaterializer(self.store, self.run_id).write_draft(paper, "revised_files")

        refs_bib = root / "refs.bib"
        bib_paths = [str(refs_bib)] if refs_bib.exists() else None
        graph = DocGraph(ast, bib_paths)

        # 逐节靶向更新
        for section in paper.get("sections", []):
            section_id = section.get("section_id")
            content = section.get("content", "")
            if not section_id or not content:
                continue
            result = graph.update_section(section_id, content)
            if result.get("status") != "ok":
                logger.warning(f"DocGraph.update_section 跳过 {section_id}: {result.get('message')}")

        # 若 paper dict 有更新后的 refs_bib，写回文件系统
        refs_bib_new = paper.get("refs_bib", "")
        if refs_bib_new:
            (root / "refs.bib").write_text(refs_bib_new, encoding="utf-8")

        # 最终一致性：main.tex input 列表 ≡ sections/ 实际文件
        sync_result = graph.sync_project()
        if sync_result.get("status") == "error":
            logger.warning(f"sync_project 报告错误: {sync_result.get('message')}")

        logger.info(f"DocGraph 靶向修订完成: {len(paper.get('sections', []))} 个 section")
        return root

    @staticmethod
    def _ordered_union(manifests: list[dict[str, Any]], field: str) -> list[Any]:
        result: list[Any] = []
        seen: set[Any] = set()
        for manifest in manifests:
            for item in manifest[field]:
                marker = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, dict) else item
                if marker not in seen:
                    seen.add(marker)
                    result.append(item)
        return result

    @staticmethod
    def _section_drafting_inputs(full_inputs: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
        required_claims = set(contract["required_claim_ids"])
        claims = [item for item in full_inputs["claims"] if item["claim_id"] in required_claims]
        source_ids = set(contract["required_source_ids"])
        for claim in claims:
            source_ids.update(claim.get("supporting_sources", []))
            source_ids.update(claim.get("contradicting_sources", []))
        bibliography = [
            item for item in full_inputs["bibliography"] if item["source_id"] in source_ids
        ]
        available_ids = {item["source_id"] for item in bibliography}
        return {
            "paper_plan": {**full_inputs["paper_plan"], "sections": [contract]},
            "document_section_ids": [
                item["section_id"] for item in full_inputs["paper_plan"]["sections"]
            ],
            "claims": claims,
            "citation_keys": {
                source_id: key for source_id, key in full_inputs["citation_keys"].items()
                if source_id in available_ids
            },
            "bibliography": bibliography,
            "experiment_results": [
                item for item in full_inputs["experiment_results"]
                if item["experiment_id"] in set(contract["required_experiment_ids"])
            ],
            "figure_specs": {
                "figures": [
                    item for item in full_inputs["figure_specs"]["figures"]
                    if item["figure_id"] in set(contract["required_figure_ids"])
                ],
                "skipped_figures": [
                    item for item in full_inputs["figure_specs"]["skipped_figures"]
                    if item["figure_id"] in set(contract["required_figure_ids"])
                ],
            },
            "academic_retrieval_provenance": full_inputs.get("academic_retrieval_provenance"),
            "language": full_inputs.get("language"),
            "latex_template": full_inputs["latex_template"],
        }

    def _context(self, stage: Stage, metadata: dict[str, Any] | None = None) -> RunContext:
        capabilities = {"artifact_read", "artifact_write"}
        if self.request.allow_web_search:
            capabilities.add("web_search")
        if stage == Stage.FINAL_AUDIT:
            capabilities.add("latex_compile")
        if stage in {Stage.INTEGRITY_AUDIT, Stage.REVIEW, Stage.RE_REVIEW, Stage.FINAL_AUDIT}:
            capabilities.add("autolib_tools")
        return RunContext(
            run_id=self.run_id,
            stage=stage,
            capabilities=frozenset(capabilities),
            metadata=metadata or {},
        )

    def _framing_inputs(self):
        material_topic = " ".join(filter(None, (item.description for item in self.request.materials)))
        return {"topic": self.request.topic or self.request.research_question or material_topic, "preliminary_question": self.request.research_question, "paper_type": self.request.paper_type.value, "language": self.request.language, "constraints": self.request.constraints, "research_domain": ""}

    def _search_inputs(self):
        return {"research_brief": self._artifact("research_brief"), "minimum_sources": self.request.ref_count, "allowed_domains": self.request.ref_domains, "language_scope": [self.request.language], "year_from": None, "year_to": None}

    def _verify_inputs(self, search):
        return {"candidates": search["candidates"], "research_question": self._artifact("research_brief")["research_question"], "minimum_verified_sources": self.request.ref_count}

    def _synthesis_source_records(self) -> list[dict[str, Any]]:
        """合成阶段的精简来源记录。

        只保留已核验且相关性≥4 的文献（与写作阶段一致，技能本身也只用这些），
        并把摘要截断到 400 字，避免把全部来源的完整摘要塞进单次请求、导致
        约 100KB 的请求体触发模型服务中途断流（RemoteProtocolError）。
        """
        sources = self._artifact("bibliography")["sources"]
        records: list[dict[str, Any]] = []
        for s in sources:
            if s.get("verification_status") != "verified" or (s.get("relevance_score") or 0) < 4:
                continue
            abstract = s.get("abstract") or ""
            slim = {
                k: s[k]
                for k in ("source_id", "title", "authors", "year", "verification_status", "relevance_score")
                if k in s
            }
            slim["abstract_snippet"] = abstract[:400] if abstract else ""
            records.append(slim)
        return records

    def _synthesis_inputs(self, sources: list[dict[str, Any]] | None = None):
        return {
            "research_brief": self._artifact("research_brief"),
            "sources": self._synthesis_source_records() if sources is None else sources,
            "language": self.request.language,
        }

    async def _synthesize_evidence_batched(self, stage: Stage) -> SkillResult:
        """按批合成证据后合并，最后做一次全局可追踪性校验。

        逐批调用把每次请求的来源数量与输出长度都限定在安全范围，避免单次
        请求过大导致模型服务断流；合并后再统一强制“至少一个 usable claim”的
        全局门槛与来源引用完整性。
        """
        records = self._synthesis_source_records()
        merged_inputs = self._synthesis_inputs(records)

        # 来源较少时直接单次合成，保持与旧流程一致的校验行为。
        if len(records) <= self.EVIDENCE_SYNTHESIS_BATCH_SIZE:
            return await self._execute("synthesize-evidence", stage, merged_inputs)

        batches = [
            records[index:index + self.EVIDENCE_SYNTHESIS_BATCH_SIZE]
            for index in range(0, len(records), self.EVIDENCE_SYNTHESIS_BATCH_SIZE)
        ]
        results: list[SkillResult] = []
        for idx, batch in enumerate(batches):
            if self.progress:
                self.progress(
                    stage.value,
                    f"综合证据 ({idx + 1}/{len(batches)})",
                    40 + int((idx / len(batches)) * 10),
                )
            result = await self.runtime.execute(
                "synthesize-evidence",
                self._synthesis_inputs(batch),
                self._context(stage, {"defer_min_usable_claims": True}),
                persist_artifact=False,
            )
            if result.status != SkillStatus.PASSED:
                return result
            results.append(result)

        merged = self._merge_synthesis_results([item.output for item in results])
        validator = self.runtime.validators.load("evidence-traceability")
        messages = validator(merged_inputs, merged, self._context(stage))
        if messages:
            return SkillResult(
                skill_id="synthesize-evidence",
                status=SkillStatus.FAILED,
                output=merged,
                issues=[ValidationIssue(validator="evidence-traceability", message=item) for item in messages],
            )
        path = self.store.save_artifact(self.run_id, "evidence_synthesis", merged)
        return SkillResult(
            skill_id="synthesize-evidence",
            status=SkillStatus.PASSED,
            output=merged,
            artifact_path=path,
            call_id=results[-1].call_id if results else None,
        )

    @staticmethod
    def _merge_synthesis_results(outputs: list[dict[str, Any]]) -> dict[str, Any]:
        """合并各批合成结果，全局重编 claim/gap 编号并保持缺口→论点的引用。"""
        claims: list[dict[str, Any]] = []
        gaps: list[dict[str, Any]] = []
        synthesis_parts: list[str] = []
        claim_seq = 0
        gap_seq = 0
        for out in outputs:
            claim_id_map: dict[str, str] = {}
            for claim in out.get("claims", []):
                claim_seq += 1
                new_id = f"CLM-{claim_seq:03d}"
                claim_id_map[claim["claim_id"]] = new_id
                claims.append({**claim, "claim_id": new_id})
            for gap in out.get("research_gaps", []):
                gap_seq += 1
                gaps.append({
                    **gap,
                    "gap_id": f"GAP-{gap_seq:03d}",
                    "related_claim_ids": [
                        claim_id_map.get(cid, cid) for cid in gap.get("related_claim_ids", [])
                    ],
                })
            text = (out.get("synthesis") or "").strip()
            if text:
                synthesis_parts.append(text)
        return {
            "synthesis": "\n\n".join(synthesis_parts) or "（分批合成未产生综合性说明）",
            "claims": claims,
            "research_gaps": gaps,
        }

    def _planning_inputs(self):
        return {
            "research_brief": self._artifact("research_brief"),
            "claims": self._artifact("evidence_synthesis")["claims"],
            "paper_type": self.request.paper_type.value,
            "target_words": self.request.target_words,
            "word_budget_min": round(self.request.target_words * self.request.word_budget_min_ratio),
            "word_budget_max": round(self.request.target_words * self.request.word_budget_max_ratio),
            "word_budget_min_ratio": self.request.word_budget_min_ratio,
            "word_budget_max_ratio": self.request.word_budget_max_ratio,
            "target_venue": self.request.target_venue,
            "available_experiment_ids": self._experiment_ids(),
            "provided_outline": self.request.outline,
            "language": self.request.language,
        }

    def _figure_inputs(self, paper_plan: dict[str, Any]):
        return {
            "figure_plan": paper_plan["figure_plan"],
            "claims": self._artifact("evidence_synthesis")["claims"],
            "experiment_results": self._experiment_results(),
        }

    def _figure_specs(self) -> dict[str, Any]:
        try:
            return self._artifact("figure_specs")
        except FileNotFoundError:
            # Backward compatibility for runs created before figure rendering
            # became a first-class stage artifact.
            return {"figures": [], "skipped_figures": []}

    def _figure_assets(self) -> dict[str, Any]:
        try:
            return self._artifact("figure_assets")
        except FileNotFoundError:
            return {"assets": []}

    def _drafting_inputs(self):
        bibliography = self._artifact("bibliography")
        usable_sources = [
            item for item in bibliography["sources"]
            if item["verification_status"] == "verified" and item.get("relevance_score", 0) >= 4
        ]
        usable_ids = {item["source_id"] for item in usable_sources}
        citation_keys = {
            source_id: key for source_id, key in bibliography["citation_keys"].items()
            if source_id in usable_ids
        }
        return {
            "paper_plan": self._artifact("paper_plan"),
            "document_section_ids": [
                item["section_id"] for item in self._artifact("paper_plan")["sections"]
            ],
            "claims": self._artifact("evidence_synthesis")["claims"],
            "citation_keys": citation_keys,
            "bibliography": usable_sources,
            "experiment_results": self._experiment_results(),
            "figure_specs": self._figure_specs(),
            "academic_retrieval_provenance": self._slim_provenance(
                self._optional_artifact(
                    "academic_retrieval_provenance",
                    {"search_log": [], "candidates": [], "failures": []},
                )
            ),
            "language": self.request.language,
            "latex_template": "\\documentclass{article}\\begin{document}...\\end{document}",
        }

    @staticmethod
    def _slim_provenance(provenance: dict[str, Any]) -> dict[str, Any]:
        """精简检索 provenance 后再喂给起草阶段。

        写作只需据 `search_log`（查询、库、命中数）如实描述检索过程；候选文献的
        完整摘要与打分对每个章节都完整带上会造成约 100KB 的输入膨胀（本例 48 篇
        约 99KB），且会在**每一次**章节调用里重复。这里保留 search_log/failures，
        并把 candidates 压到轻量字段（去掉 abstract 等）。
        """
        if not isinstance(provenance, dict):
            return provenance
        slim_candidates = [
            {
                key: candidate[key]
                for key in ("source_id", "title", "year", "verification_status")
                if key in candidate
            }
            for candidate in provenance.get("candidates", [])
            if isinstance(candidate, dict)
        ]
        return {
            "search_log": provenance.get("search_log", []),
            "candidates": slim_candidates,
            "failures": provenance.get("failures", []),
        }

    def _audit_inputs(self):
        return {
            "draft": self._artifact("paper_draft"),
            "claims": self._artifact("evidence_synthesis")["claims"],
            "verified_source_ids": [item["source_id"] for item in self._artifact("bibliography")["sources"] if item["verification_status"] == "verified"],
            "experiment_ids": self._experiment_ids(),
            "section_contracts": self._artifact("paper_plan")["sections"],
            "language": self.request.language,
            "autolib_structural_report": self._autolib_structural_check(),
            **self._temporal_context(),
        }

    def _review_inputs(self, role):
        return {
            "paper": self._latest_paper(),
            "reviewer_role": role,
            "claims": self._artifact("evidence_synthesis")["claims"],
            "integrity_report": self._artifact("integrity_report"),
            "entry_mode": self._enum_value(self.request.entry_mode, "from_topic"),
            "paper_type": self.request.paper_type,
            "target_stage": self._enum_value(self.request.target_stage, "HANDOFF_TO_C"),
            "available_material_ids": self._available_material_ids(),
            "language": self.request.language,
            **self._temporal_context(),
        }

    def _revision_plan_inputs(self):
        return {
            "review_reports": self.review_reports,
            "available_material_ids": self._available_material_ids(),
            "entry_mode": self._enum_value(self.request.entry_mode, "from_topic"),
            "paper_type": self.request.paper_type,
            "language": self.request.language,
        }

    def _revision_inputs(self):
        roadmap = self._artifact("revision_roadmap")
        try:
            # Load rereview_report directly from disk — _invalidate_from may
            # have removed it from artifact_versions after RE_REVIEW failure.
            runs_dir = self.store.run_dir(self.run_id)
            versions = sorted(
                (runs_dir / "artifacts").glob("rereview_report.v*.json"),
                key=lambda path: int(path.stem.rsplit(".v", 1)[-1]),
            )
            if versions:
                rereview_path = versions[-1]
                rereview = json.loads(rereview_path.read_text(encoding="utf-8"))
                needs_attention = {
                    item["item_id"] for item in rereview.get("item_checks", [])
                    if item["status"] in ("blocked_by_materials", "unresolved")
                }
                if needs_attention:
                    roadmap["items"] = [
                        item for item in roadmap["items"]
                        if item["item_id"] in needs_attention
                    ]
        except Exception:
            pass
        inputs = {
            "paper": self._latest_paper(),
            "revision_roadmap": roadmap,
            "available_material_ids": self._available_material_ids(),
            "verified_source_ids": [item["source_id"] for item in self._artifact("bibliography")["sources"] if item["verification_status"] == "verified"],
            "experiment_ids": self._experiment_ids(),
            "figure_specs": self._figure_specs(),
            "language": self.request.language,
            "revision_round": {
                "current": self.store.load_state(self.run_id).revision_round,
                "max": self.request.max_revision_rounds,
            },
        }
        failure = getattr(self, "_last_failure_context", None)
        if failure:
            inputs["previous_failure"] = {
                "failed_stage": failure["failed_stage"],
                "reason": failure["reason"],
                "attempt": failure["revision_round"],
                "max_attempts": failure["max_revision_rounds"],
                "compile_error": failure.get("compile_error"),
                "open_issues": failure.get("open_issues", []),
            }
        return inputs

    def _rereview_inputs(self):
        revised = self._artifact("revised_paper")
        inputs = {
            "revised_paper": revised["paper"],
            "revision_roadmap": self._artifact("revision_roadmap"),
            "revision_log": revised["revision_log"],
            "responses": revised["responses"],
            "revision_round": {
                "current": self.store.load_state(self.run_id).revision_round,
                "max": self.request.max_revision_rounds,
            },
            "language": self.request.language,
            **self._temporal_context(),
        }
        failure = getattr(self, "_last_failure_context", None)
        if failure:
            inputs["previous_failure"] = {
                "failed_stage": failure["failed_stage"],
                "reason": failure["reason"],
                "attempt": failure["revision_round"],
                "max_attempts": failure["max_revision_rounds"],
                "compile_error": failure.get("compile_error"),
                "open_issues": failure.get("open_issues", []),
            }
        return inputs

    def _final_audit_inputs(self):
        compile_report = self._compile_report()
        self._last_compile_report = compile_report
        self.store.save_artifact(self.run_id, "compile_report", compile_report)
        state = self.store.load_state(self.run_id)
        return {
            "paper": self._latest_paper(),
            "revision_roadmap": self._artifact("revision_roadmap"),
            "rereview_report": self._artifact("rereview_report"),
            "latex_compile_success": compile_report["status"] == "ok",
            "latex_compile_report": compile_report,
            "revision_round": {
                "current": state.revision_round,
                "max": self.request.max_revision_rounds,
            },
            "language": self.request.language,
            **self._temporal_context(),
        }

    def _handoff_inputs(self):
        final = self._artifact("final_audit")
        return {"run_id": self.run_id, "paper": self._latest_paper(), "language": self.request.language, "target_venue": self.request.target_venue, "final_audit": final, "artifact_refs": {"claim_evidence_map": "evidence_synthesis", "final_audit": "final_audit", "provenance": "model_calls/"}}

    @staticmethod
    def _temporal_context() -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        return {
            "current_date": now.date().isoformat(),
            "current_year": now.year,
        }

    @staticmethod
    def _enum_value(value: Any, default: str) -> str:
        if value is None:
            return default
        return str(getattr(value, "value", value))

    def _stage_gate(self, stage: Stage, results: list[SkillResult]) -> str | None:
        output = results[-1].output
        if stage == Stage.INTEGRITY_AUDIT and output["verdict"] == "fail":
            blocking = [
                f"{item['check_id']}: {item['message']}"
                for item in output.get("checks", [])
                if item.get("severity") in {"major", "critical"}
            ]
            detail = "; ".join(blocking)
            return f"完整性审计存在 major/critical 问题：{detail}" if detail else "完整性审计存在 major/critical 问题"
        if stage == Stage.RE_REVIEW and output["verdict"] != "pass":
            return f"复审未通过: {output['verdict']}"
        if stage == Stage.FINAL_AUDIT and output["verdict"] != "ready_for_handoff":
            if getattr(self, "_last_compile_report", {}).get("error_kind") != "toolchain_unavailable":
                self._merge_final_audit_issues_into_revision_roadmap(output)
            details = "; ".join(
                str(item.get("message") or item.get("problem") or item.get("issue_id"))
                for item in output.get("open_issues", [])
            )
            return f"最终审计未通过: {details}" if details else "最终审计未通过"
        return None

    def _rereview_rerun_stage(self, report: dict[str, Any]) -> Stage:
        """Pick one upstream rerun target for all blocking re-review findings."""
        allowed = {
            Stage.RESEARCH_FRAMING,
            Stage.EVIDENCE_COLLECTION,
            Stage.EVIDENCE_SYNTHESIS,
            Stage.PAPER_PLANNING,
            Stage.DRAFTING,
            Stage.REVIEW,
            Stage.REVISION,
        }
        roadmap = {
            item.get("item_id"): item
            for item in self._artifact("revision_roadmap").get("items", [])
            if isinstance(item, dict) and item.get("item_id")
        }
        candidates: list[Stage] = []
        for item in report.get("item_checks", []):
            if item.get("status") != "unresolved":
                continue
            if not roadmap.get(item.get("item_id"), {}).get("must_fix", True):
                continue
            candidates.append(self._coerce_origin_stage(item.get("origin_stage"), allowed))
        for issue in report.get("new_issues", []):
            if issue.get("severity") not in {"major", "critical"}:
                continue
            candidates.append(self._coerce_origin_stage(issue.get("origin_stage"), allowed))
        if not candidates:
            return Stage.REVISION
        return min(candidates, key=lambda stage: list(Stage).index(stage))

    @staticmethod
    def _coerce_origin_stage(value: Any, allowed: set[Stage]) -> Stage:
        try:
            stage = Stage(str(value))
        except ValueError:
            return Stage.REVISION
        return stage if stage in allowed else Stage.REVISION

    def _latest_paper(self):
        try:
            return self._artifact("revised_paper")["paper"]
        except FileNotFoundError:
            return self._artifact("paper_draft")

    def _artifact(self, name):
        return self.store.load_artifact(self.run_id, name)

    def _retry_count(self, stage: Stage) -> int:
        try:
            return self.store.load_state(self.run_id).stage_attempts.get(stage, 1)
        except Exception:
            return 1

    def _optional_artifact(self, name: str, default: Any):
        try:
            return self._artifact(name)
        except FileNotFoundError:
            return default

    def _autolib_structural_check(self) -> dict | None:
        """解析物化后的 LaTeX，检查 broken refs 和缺失 cite 条目。"""
        from autolib.latex_parser import LatexParser
        from autolib.doc_graph import DocGraph

        run_dir = self.store.run_dir(self.run_id)
        root = run_dir / ("revised_files" if (run_dir / "revised_files").exists() else "paper_files")
        if not root.is_dir():
            return None

        main_tex = root / "main.tex"
        if not main_tex.exists():
            return None

        try:
            paper = LatexParser().parse_project(main_tex)
        except Exception as e:
            return {"parse_error": str(e), "broken_refs": [], "uncached_cites": []}

        refs_bib = root / "refs.bib"
        bib_paths = [str(refs_bib)] if refs_bib.exists() else None
        graph = DocGraph(paper, bib_paths)

        return {
            "parse_error": None,
            "broken_refs": graph.broken_refs(),
            "uncached_cites": graph.uncached_cites(),
            "section_count": len(paper.all_sections),
        }

    def _experiment_ids(self):
        return [Path(path).stem for path in self.request.experiment_data_paths]

    def _experiment_results(self):
        return [{"experiment_id": Path(path).stem, "path": path} for path in self.request.experiment_data_paths]

    def _available_material_ids(self):
        return [item.material_id for item in self.request.materials] + self._experiment_ids()

    def _compile_report(self) -> dict[str, Any]:
        root = self.store.run_dir(self.run_id) / ("revised_files" if (self.store.run_dir(self.run_id) / "revised_files").exists() else "paper_files")
        asset_issues = validate_materialized_figures(root)
        if asset_issues:
            return {
                "status": "error", "error_kind": "document_error",
                "log": "Resource integrity failed: " + "; ".join(asset_issues),
                "pdf_path": None,
            }
        if self.compile_fn:
            try:
                result = self.compile_fn(root)
            except Exception as exc:
                return {"status": "error", "error_kind": "compiler_error", "log": f"{type(exc).__name__}: {exc}", "pdf_path": None}
        else:
            try:
                from server.services.compile_svc import compile_latex
                result = compile_latex(root)
            except Exception as exc:
                return {"status": "error", "error_kind": "compiler_error", "log": f"{type(exc).__name__}: {exc}", "pdf_path": None}
        if isinstance(result, bool):
            return {
                "status": "ok" if result else "error",
                "error_kind": None if result else "unknown",
                "log": "compile_fn returned true" if result else "compile_fn returned false without diagnostics",
                "pdf_path": None,
            }
        log = str(result.get("log") or "No compiler diagnostics were returned")
        error_kind = result.get("error_kind")
        if result.get("status") != "ok" and not error_kind:
            error_kind = "toolchain_unavailable" if "未找到 xelatex" in log or "xelatex" in log.lower() and "not found" in log.lower() else "document_error"
        return {
            "status": "ok" if result.get("status") == "ok" else "error",
            "error_kind": None if result.get("status") == "ok" else error_kind,
            "log": log,
            "pdf_path": result.get("pdf_path"),
        }

    def _merge_final_audit_issues_into_revision_roadmap(self, audit: dict[str, Any]) -> None:
        """Convert failed release gates into work consumed by REVISION."""
        roadmap = self._artifact("revision_roadmap")
        items = list(roadmap.get("items", []))
        existing = {
            finding_id
            for item in items
            for finding_id in item.get("source_finding_ids", [])
        }
        for index, issue in enumerate(audit.get("open_issues", []), start=1):
            issue_id = str(issue.get("issue_id") or f"FINAL-AUDIT-{index:03d}")
            if issue_id in existing:
                continue
            items.append({
                "item_id": f"ITEM-{len(items) + 1:03d}",
                "source_finding_ids": [issue_id],
                "source_reviewers": ["final_audit"],
                "severity": issue.get("severity", "major"),
                "location": issue.get("location", "paper package"),
                "problem": issue.get("message", "Final audit gate failed"),
                "required_action": issue.get("required_action", "Resolve the failed gate and verify it again."),
                "required_materials": [],
                "acceptance_criteria": issue.get("acceptance_criteria", ["The corresponding final-audit gate passes."]),
                "must_fix": True,
                "status": "pending",
            })
        updated = dict(roadmap)
        updated["decision"] = "major_revision"
        updated["items"] = items
        self.store.save_artifact(self.run_id, "revision_roadmap", updated)

    def _materialize_handoff(self, manifest):
        materializer = PaperMaterializer(self.store, self.run_id)
        materializer.write_handoff(
            self._latest_paper(), manifest,
            {
                "claim_evidence_map": self._artifact("evidence_synthesis"),
                "final_audit": self._artifact("final_audit"),
                "figure_specs": self._figure_specs(),
                "figure_assets": self._figure_assets(),
                "provenance": {"run_id": self.run_id},
            },
        )
        materializer.publish_to_project(self._latest_paper(), mode=self.request.mode)

    def _seed_entry_artifacts(self) -> str | None:
        mode = self.request.entry_mode or IntakeService().detect_entry_mode(self.request)
        if mode == EntryMode.FROM_LITERATURE:
            try:
                path = self._resolve_input_path(self.request.literature_path or "")
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, list):
                    candidates = raw
                elif isinstance(raw, dict):
                    candidates = raw.get("candidates", raw.get("sources"))
                else:
                    candidates = None
                if not isinstance(candidates, list) or not candidates:
                    return "文献 JSON 必须是非空数组，或包含非空 candidates/sources 数组"
                required = {"title", "authors", "year"}
                normalized: list[dict[str, Any]] = []
                for index, item in enumerate(candidates, start=1):
                    if not isinstance(item, dict) or not required.issubset(item):
                        return f"第 {index} 条文献缺少 title、authors 或 year"
                    candidate = dict(item)
                    candidate["source_id"] = candidate.get("source_id") or f"SRC-{index:03d}"
                    candidate.setdefault("doi", None)
                    candidate.setdefault("arxiv_id", None)
                    candidate.setdefault("url", None)
                    if not any(candidate.get(key) for key in ("doi", "arxiv_id", "url")):
                        return f"{candidate['source_id']} 缺少 DOI、arXiv ID 或 URL，无法核验身份"
                    normalized.append(candidate)
                self.store.save_artifact(
                    self.run_id,
                    "research_brief",
                    {
                        "research_question": self.request.research_question,
                        "sub_questions": [],
                        "hypotheses": [],
                        "scope": {"in_scope": [self.request.topic or self.request.research_question], "out_of_scope": []},
                        "methodology": {"type": self.request.paper_type.value, "design": "user-provided literature verification", "data_requirements": []},
                        "keywords": [],
                        "ethical_flags": [],
                    },
                )
                self.store.save_artifact(
                    self.run_id,
                    "literature_search",
                    {"search_log": [], "candidates": normalized, "failures": []},
                )
            except (OSError, json.JSONDecodeError) as exc:
                return f"无法读取 literature_path: {exc}"
        if mode == EntryMode.FROM_OUTLINE:
            self.store.save_artifact(
                self.run_id,
                "research_brief",
                {"research_question": self.request.research_question or self.request.topic or "Research question supplied by outline", "keywords": []},
            )
            self.store.save_artifact(self.run_id, "evidence_synthesis", {"synthesis": "User-supplied outline entry", "claims": [], "research_gaps": []})
            self.store.save_artifact(self.run_id, "bibliography", {"sources": [], "citation_keys": {}, "verification_summary": {"verified_count": 0, "unverified_count": 0}})
        if mode in {EntryMode.FROM_DRAFT, EntryMode.FROM_REVIEWS}:
            if not self.request.draft_path:
                return "该入口需要 draft_path"
            try:
                paper = self._read_paper(self.request.draft_path)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                return f"无法读取草稿: {exc}"
            self.store.save_artifact(self.run_id, "paper_draft", paper)
            self.store.save_artifact(self.run_id, "evidence_synthesis", {"synthesis": "Existing draft entry", "claims": [], "research_gaps": []})
            self.store.save_artifact(self.run_id, "bibliography", {"sources": [], "citation_keys": {}, "verification_summary": {"verified_count": 0, "unverified_count": 0}})
            self.store.save_artifact(self.run_id, "paper_plan", {"title": self.request.topic or "Existing draft", "argument": "Existing draft supplied by user", "sections": [], "figure_plan": []})
        if mode == EntryMode.FROM_REVIEWS:
            roadmaps = []
            for review_path in self.request.review_paths:
                try:
                    payload = json.loads(self._resolve_input_path(review_path).read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    return f"评审入口当前要求 JSON 路线图: {exc}"
                if "items" in payload:
                    roadmaps.extend(payload["items"])
            if not roadmaps and self.request.review_paths:
                return "评审 JSON 中缺少 items 修订路线"
            self.store.save_artifact(self.run_id, "revision_roadmap", {"decision": "major_revision", "items": roadmaps})
        return None

    def _read_paper(self, path_value: str) -> dict[str, Any]:
        path = self._resolve_input_path(path_value)
        if path.suffix.lower() == ".json":
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not {"main_tex", "sections", "refs_bib", "manifest"}.issubset(payload):
                raise ValueError("草稿 JSON 缺少 main_tex/sections/refs_bib/manifest")
            return payload
        if path.suffix.lower() == ".tex":
            return {"main_tex": path.read_text(encoding="utf-8"), "sections": [], "refs_bib": "", "manifest": {"emitted_claim_ids": [], "used_source_ids": [], "used_experiment_ids": [], "figures": [], "numeric_claims": [], "unresolved_gaps": []}}
        raise ValueError("当前可执行入口支持 .json 或 .tex 草稿；PDF/DOCX 需先转换")

    def _resolve_input_path(self, path_value: str) -> Path:
        path = Path(path_value)
        resolved = path.resolve() if path.is_absolute() else (self.paper_dir / path).resolve()
        try:
            resolved.relative_to(self.paper_dir)
        except ValueError as exc:
            raise ValueError("入口材料路径必须位于当前项目目录内") from exc
        return resolved

    def _success_result(self):
        return {"status": "ok", "run_id": self.run_id, "handoff_dir": str(self.store.run_dir(self.run_id) / "handoff"), "manifest": self._artifact("handoff_to_c")}

    def _recover_interrupted_state(self, machine: StateMachine) -> None:
        interrupted = machine.state
        if interrupted.status in {RunStatus.RUNNING, RunStatus.VALIDATING}:
            interrupted.status = RunStatus.RETRY_PENDING
            interrupted.blocked_reason = "检测到上次执行中断，重新运行当前阶段"
            self.store.save_state(interrupted)

    def _notify(self, stage, message, percent):
        if self.progress:
            self.progress(stage, message, percent)

    @staticmethod
    def _percent(stage: Stage):
        return 5 + int(90 * list(Stage).index(stage) / (len(Stage) - 1))
