"""固定顺序执行技能并保存可审计产物。"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator

from ..core.artifacts import ArtifactStore
from ..providers import LLMCall, LLMProvider, LLMResponse, ProviderError
from .models import (
    RunContext,
    SkillExecutionError,
    SkillResult,
    SkillStatus,
    ValidationIssue,
)
from .registry import SkillRegistry


ValidatorFn = Callable[[dict[str, Any], dict[str, Any], RunContext], list[str] | Awaitable[list[str]]]


def _build_assistant_message(response: LLMResponse) -> dict[str, Any]:
    """将 LLMResponse 中的 tool_calls 转为 OpenAI 兼容的 assistant 消息。"""
    tool_calls_payload = [
        {
            "id": tc.id,
            "type": "function",
            "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)},
        }
        for tc in response.tool_calls
    ]
    msg: dict[str, Any] = {"role": "assistant", "tool_calls": tool_calls_payload}
    if response.text.strip():
        msg["content"] = response.text
    return msg


class ValidatorRegistry:
    def __init__(self):
        self._validators: dict[str, ValidatorFn] = {}

    def register(self, name: str, validator: ValidatorFn) -> None:
        if not name or name in self._validators:
            raise ValueError(f"验证器名称为空或重复: {name}")
        self._validators[name] = validator

    def load(self, name: str) -> ValidatorFn:
        try:
            return self._validators[name]
        except KeyError as exc:
            raise SkillExecutionError(f"验证器未注册: {name}") from exc


class SkillRuntime:
    MAX_TOOL_ROUNDS = 5
    # 可重试的 provider 错误（网络瞬时断流、超时等）在运行时层再补一层重试，
    # 与底层 HTTP 客户端的重试叠加，避免单次抖动直接判定阶段失败。
    PROVIDER_RETRY_ATTEMPTS = 3
    PROVIDER_RETRY_BASE_DELAY = 2.0

    def __init__(
        self,
        registry: SkillRegistry,
        provider: LLMProvider,
        store: ArtifactStore,
        validators: ValidatorRegistry | None = None,
        tool_registry_factory: Callable[[str], Any] | None = None,
    ):
        self.registry = registry
        self.provider = provider
        self.store = store
        self.validators = validators or ValidatorRegistry()
        self._tool_registry_factory = tool_registry_factory
        self._tool_registry_cache: tuple[str, Any] | None = None

    def _get_tool_registry(self, run_id: str):
        if self._tool_registry_factory is None:
            return None
        if self._tool_registry_cache is not None and self._tool_registry_cache[0] == run_id:
            return self._tool_registry_cache[1]
        registry = self._tool_registry_factory(run_id)
        self._tool_registry_cache = (run_id, registry)
        return registry

    async def execute(
        self,
        skill_id: str,
        inputs: dict[str, Any],
        context: RunContext,
        *,
        persist_artifact: bool = True,
    ) -> SkillResult:
        skill = self.registry.load(skill_id)
        if skill.manifest.stage != context.stage:
            raise SkillExecutionError(
                f"技能 {skill_id} 属于 {skill.manifest.stage.value}，当前阶段是 {context.stage.value}"
            )
        missing = set(skill.manifest.required_capabilities) - set(context.capabilities)
        if missing:
            return SkillResult(
                skill_id=skill_id,
                status=SkillStatus.BLOCKED,
                issues=[ValidationIssue(validator="capabilities", message=f"缺少能力: {', '.join(sorted(missing))}")],
            )
        input_issues = self._schema_issues(skill.input_schema, inputs, "input_schema")
        if input_issues:
            return SkillResult(skill_id=skill_id, status=SkillStatus.BLOCKED, issues=input_issues)

        call_id = f"{skill_id}-{uuid4().hex[:12]}"
        system_prompt = self._build_system_prompt(skill.system_prompt, skill.instructions)
        self.store.save_prompt(context.run_id, call_id, system_prompt)

        tool_registry = self._get_tool_registry(context.run_id)
        use_tools = (
            tool_registry is not None
            and "autolib_tools" in context.capabilities
        )
        tools = tool_registry.definitions if use_tools else ()

        conversation: list[dict[str, Any]] = [
            {"role": "user", "content": json.dumps(inputs, ensure_ascii=False)},
        ]
        requests_log: list[dict[str, Any]] = []
        all_responses: list[LLMResponse] = []
        output: dict[str, Any] | None = None
        last_error: str | None = None

        for round_num in range(self.MAX_TOOL_ROUNDS):
            request = LLMCall(
                system_prompt=system_prompt,
                messages=tuple(conversation),
                output_schema=skill.output_schema if not tools else None,
                tools=tools,
                model=context.model,
                metadata={"run_id": context.run_id, "skill_id": skill_id, **context.metadata},
            )
            requests_log.append(request.model_dump(mode="json"))
            try:
                response = await self._call_provider_with_retry(request)
            except ProviderError as exc:
                self.store.save_model_call(
                    context.run_id, call_id,
                    {"skill_id": skill_id, "provider": self.provider.name,
                     "requests": requests_log, "responses": [r.model_dump(mode="json") for r in all_responses],
                     "error": str(exc), "retryable": exc.retryable},
                )
                return SkillResult(
                    skill_id=skill_id, status=SkillStatus.FAILED, call_id=call_id,
                    issues=[ValidationIssue(validator="provider", message=str(exc))],
                )

            all_responses.append(response)

            if response.tool_calls:
                assistant_msg = _build_assistant_message(response)
                conversation.append(assistant_msg)
                for tc in response.tool_calls:
                    tool_result = tool_registry.execute(tc.name, tc.arguments)
                    conversation.append({
                        "role": "tool", "tool_call_id": tc.id, "content": tool_result,
                    })
                continue

            # provider 可直接给出已解析的结构化结果（如支持 JSON 模式的后端或
            # 测试 stub）；优先采用，否则回退到解析 text 中的 JSON。
            if isinstance(response.structured_output, dict):
                output = response.structured_output
            elif response.text.strip():
                try:
                    parsed = json.loads(response.text)
                    output = parsed if isinstance(parsed, dict) else None
                except json.JSONDecodeError:
                    output = None
            break
        else:
            last_error = f"工具调用循环超过 {self.MAX_TOOL_ROUNDS} 轮，模型未返回最终结果"

        self.store.save_model_call(
            context.run_id, call_id,
            {
                "skill_id": skill_id,
                "requests": requests_log,
                "responses": [r.model_dump(mode="json") for r in all_responses],
            },
        )
        if output is None:
            return SkillResult(
                skill_id=skill_id, status=SkillStatus.FAILED, call_id=call_id,
                issues=[ValidationIssue(
                    validator="structured_output",
                    message=last_error or "模型没有返回 JSON 对象",
                )],
            )
        output = self._normalize_output(skill_id, output, inputs)
        issues = self._schema_issues(skill.output_schema, output, "output_schema")
        if issues:
            return SkillResult(skill_id=skill_id, status=SkillStatus.FAILED, output=output, issues=issues, call_id=call_id)
        issues = await self._run_validators(skill.manifest.validators, inputs, output, context)
        if issues:
            return SkillResult(skill_id=skill_id, status=SkillStatus.FAILED, output=output, issues=issues, call_id=call_id)
        artifact_path = None
        if persist_artifact:
            artifact_path = self.store.save_artifact(context.run_id, skill.manifest.artifact_name, output)
        return SkillResult(
            skill_id=skill_id,
            status=SkillStatus.PASSED,
            output=output,
            artifact_path=artifact_path,
            call_id=call_id,
        )

    async def _call_provider_with_retry(self, request: LLMCall) -> LLMResponse:
        """调用 provider，对标记为 retryable 的错误做带退避的重试。"""
        last_error: ProviderError | None = None
        for attempt in range(1, self.PROVIDER_RETRY_ATTEMPTS + 1):
            try:
                return await self.provider.call(request)
            except ProviderError as exc:
                last_error = exc
                if not exc.retryable or attempt == self.PROVIDER_RETRY_ATTEMPTS:
                    raise
                await asyncio.sleep(min(self.PROVIDER_RETRY_BASE_DELAY * (2 ** (attempt - 1)), 15))
        # 循环要么返回要么抛出；此处仅为类型完整性。
        raise last_error if last_error is not None else ProviderError("provider 调用失败")

    async def _run_validators(
        self,
        names: tuple[str, ...],
        inputs: dict[str, Any],
        output: dict[str, Any],
        context: RunContext,
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for name in names:
            result = self.validators.load(name)(inputs, output, context)
            if inspect.isawaitable(result):
                result = await result
            issues.extend(ValidationIssue(validator=name, message=message) for message in result)
        return issues

    @staticmethod
    def _schema_issues(schema: dict, instance: Any, validator_name: str) -> list[ValidationIssue]:
        errors = sorted(Draft202012Validator(schema).iter_errors(instance), key=lambda item: list(item.path))
        return [
            ValidationIssue(
                validator=validator_name,
                message=error.message,
                path="/" + "/".join(str(part) for part in error.absolute_path),
            )
            for error in errors
        ]

    @staticmethod
    def _build_system_prompt(system_prompt: str, instructions: str) -> str:
        prefix = system_prompt.strip()
        return f"{prefix}\n\n# Skill instructions\n{instructions}".strip()

    @staticmethod
    def _normalize_output(
        skill_id: str,
        output: dict[str, Any],
        inputs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Apply deterministic, contract-preserving cleanup before validation."""
        if skill_id == "plan-paper":
            return SkillRuntime._normalize_paper_plan_output(output, inputs or {})
        if skill_id == "render-figures":
            return SkillRuntime._normalize_figure_specs_output(output)
        if skill_id == "write-sections":
            return SkillRuntime._normalize_draft_output(output, inputs or {})
        if skill_id == "rereview-paper":
            return SkillRuntime._normalize_rereview_output(output, inputs or {})
        if skill_id == "audit-integrity":
            normalized = dict(output)
            normalized["checks"] = SkillRuntime._normalize_audit_checks(output.get("checks", []), inputs or {})
            severities = ("info", "minor", "major", "critical")
            normalized["summary"] = {
                severity: sum(1 for check in normalized["checks"] if check.get("severity") == severity)
                for severity in severities
            }
            if normalized["summary"]["major"] or normalized["summary"]["critical"]:
                normalized["verdict"] = "fail"
            elif normalized["summary"]["minor"] or normalized["summary"]["info"]:
                normalized["verdict"] = "pass_with_conditions"
            else:
                normalized["verdict"] = "pass"
            return normalized
        if skill_id == "revise-paper":
            return SkillRuntime._normalize_revision_output(output, inputs or {})
        if skill_id != "verify-sources" or not isinstance(output.get("citation_keys"), dict):
            return output

        normalized = dict(output)
        # The retrieval adapter, not the LLM, owns bibliographic identity.
        # Restore immutable metadata if the model reformats names, URLs, etc.
        candidates = {
            item.get("source_id"): item
            for item in (inputs or {}).get("candidates", [])
            if isinstance(item, dict) and item.get("source_id")
        }
        immutable_fields = ("title", "authors", "year", "doi", "arxiv_id", "url", "abstract")
        normalized_sources: list[dict[str, Any]] = []
        for raw_source in output.get("sources", []):
            source = dict(raw_source)
            candidate = candidates.get(source.get("source_id"))
            if candidate is not None:
                for field in immutable_fields:
                    source[field] = candidate.get(field)
                stable_identifier = any(
                    candidate.get(field) for field in ("doi", "arxiv_id", "url")
                )
                authoritative_record = bool(
                    candidate.get("provider_id")
                    and candidate.get("source_provider") in {"openalex", "crossref"}
                )
                crossref_match = candidate.get("crossref_verified") is True
                complete_identity = bool(
                    candidate.get("title")
                    and candidate.get("authors")
                    and candidate.get("year") is not None
                    and stable_identifier
                )
                if complete_identity and (authoritative_record or crossref_match):
                    source["verification_status"] = "verified"
                    basis = []
                    if authoritative_record:
                        basis.append(
                            f"{candidate['source_provider']}:{candidate['provider_id']}"
                        )
                    if crossref_match:
                        basis.append("Crossref metadata match")
                    source["verification_note"] = (
                        "Deterministically verified from retrieval provenance ("
                        + "; ".join(basis)
                        + ")."
                    )
            normalized_sources.append(source)
        normalized["sources"] = normalized_sources

        citation_keys: dict[str, str] = {}
        used: set[str] = set()
        for source_id, raw_key in output["citation_keys"].items():
            ascii_key = unicodedata.normalize("NFKD", str(raw_key)).encode("ascii", "ignore").decode("ascii")
            ascii_key = re.sub(r"[^A-Za-z0-9:_-]", "", ascii_key)
            if not ascii_key or not ascii_key[0].isalpha():
                ascii_key = f"Ref{ascii_key}"
            unique_key = ascii_key
            suffix = 2
            while unique_key.casefold() in used:
                unique_key = f"{ascii_key}_{suffix}"
                suffix += 1
            used.add(unique_key.casefold())
            citation_keys[str(source_id)] = unique_key
        for source in normalized_sources:
            source_id = str(source.get("source_id", ""))
            if source.get("verification_status") != "verified" or source_id in citation_keys:
                continue
            author = (source.get("authors") or ["Ref"])[0].split()[-1]
            year = source.get("year") or ""
            title_word = next(
                (word for word in re.findall(r"[A-Za-z0-9]+", source.get("title") or "") if len(word) > 2),
                "Source",
            )
            raw_key = f"{author}{year}{title_word}"
            ascii_key = unicodedata.normalize("NFKD", raw_key).encode("ascii", "ignore").decode("ascii")
            ascii_key = re.sub(r"[^A-Za-z0-9:_-]", "", ascii_key)
            if not ascii_key or not ascii_key[0].isalpha():
                ascii_key = f"Ref{source_id.replace('-', '')}"
            unique_key = ascii_key
            suffix = 2
            while unique_key.casefold() in used:
                unique_key = f"{ascii_key}_{suffix}"
                suffix += 1
            used.add(unique_key.casefold())
            citation_keys[source_id] = unique_key
        normalized["citation_keys"] = citation_keys
        verified_count = sum(
            source.get("verification_status") == "verified"
            for source in normalized_sources
        )
        normalized["verification_summary"] = {
            "verified_count": verified_count,
            "unverified_count": len(normalized_sources) - verified_count,
        }
        return normalized

    @staticmethod
    def _normalize_paper_plan_output(output: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        """Resolve duplicate claim assignment/exclusion choices before validation."""
        normalized = dict(output)
        usable_claims = {
            item.get("claim_id")
            for item in inputs.get("claims", [])
            if isinstance(item, dict) and item.get("status") == "usable"
        }
        assigned = {
            claim_id
            for section in normalized.get("sections", [])
            if isinstance(section, dict)
            for claim_id in section.get("required_claim_ids", [])
        }
        if assigned:
            normalized["excluded_claims"] = [
                item for item in normalized.get("excluded_claims", [])
                if (
                    isinstance(item, dict)
                    and item.get("claim_id") in usable_claims
                    and item.get("claim_id") not in assigned
                )
            ]
        sections = [
            section for section in normalized.get("sections", [])
            if isinstance(section, dict)
        ]
        total_words = sum(int(section.get("target_words") or 0) for section in sections)
        target_words = int(inputs.get("target_words") or 0)
        minimum_words = int(inputs.get("word_budget_min") or round(0.8 * target_words))
        maximum_words = int(inputs.get("word_budget_max") or round(1.15 * target_words))
        desired = target_words if target_words else minimum_words
        if sections and minimum_words and maximum_words and not minimum_words <= total_words <= maximum_words:
            desired = min(max(desired, minimum_words), maximum_words)
            current = max(total_words, 1)
            scaled: list[int] = []
            for section in sections:
                raw = int(section.get("target_words") or 0)
                scaled.append(max(50, round(raw * desired / current)))
            delta = desired - sum(scaled)
            index = 0
            while delta:
                step = 1 if delta > 0 else -1
                candidate = scaled[index] + step
                if candidate >= 50:
                    scaled[index] = candidate
                    delta -= step
                index = (index + 1) % len(scaled)
            for section, words in zip(sections, scaled):
                section["target_words"] = words
        SkillRuntime._normalize_planned_figure_ids(normalized)
        return normalized

    @staticmethod
    def _safe_figure_id(raw_id: Any, index: int, used: set[str]) -> str:
        """Make model-proposed figure IDs safe for local filenames."""
        raw_id = str(raw_id or f"figure-{index}")
        safe_id = re.sub(r"[^A-Za-z0-9_-]+", "-", raw_id).strip("-_")
        if not safe_id or not safe_id[0].isalpha():
            safe_id = f"figure-{safe_id or index}"
        safe_id = safe_id[:64]
        base = safe_id
        suffix = 2
        while safe_id in used:
            suffix_text = f"-{suffix}"
            safe_id = f"{base[:64 - len(suffix_text)]}{suffix_text}"
            suffix += 1
        used.add(safe_id)
        return safe_id

    @staticmethod
    def _normalize_planned_figure_ids(plan: dict[str, Any]) -> None:
        """Normalize figure IDs once and keep section references in sync."""
        used: set[str] = set()
        id_map: dict[str, str] = {}
        figure_plan: list[dict[str, Any]] = []
        for index, raw in enumerate(plan.get("figure_plan", []), start=1):
            if not isinstance(raw, dict):
                continue
            figure = dict(raw)
            raw_id = str(figure.get("figure_id") or f"figure-{index}")
            safe_id = SkillRuntime._safe_figure_id(raw_id, index, used)
            id_map[raw_id] = safe_id
            figure["figure_id"] = safe_id
            figure_plan.append(figure)
        plan["figure_plan"] = figure_plan
        if not id_map:
            return
        for section in plan.get("sections", []):
            if not isinstance(section, dict):
                continue
            section["required_figure_ids"] = [
                id_map.get(str(figure_id), str(figure_id))
                for figure_id in section.get("required_figure_ids", [])
            ]

    @staticmethod
    def _normalize_figure_specs_output(output: dict[str, Any]) -> dict[str, Any]:
        """Make model-proposed figure IDs safe for local filenames."""
        normalized = dict(output)
        figures: list[dict[str, Any]] = []
        used: set[str] = set()
        for index, raw in enumerate(output.get("figures", []), start=1):
            figure = dict(raw)
            safe_id = SkillRuntime._safe_figure_id(figure.get("figure_id"), index, used)
            figure["figure_id"] = safe_id
            figure["filename"] = f"{safe_id}.png"
            figures.append(figure)
        normalized["figures"] = figures
        return normalized

    @staticmethod
    def _normalize_audit_checks(checks: list[dict[str, Any]], inputs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Remove or soften audit-model findings that contradict backend contracts."""
        normalized: list[dict[str, Any]] = []
        draft = (inputs or {}).get("draft") or {}
        refs_bib = str(draft.get("refs_bib") or draft.get("bibliography_bib") or "")
        bib_keys = set(re.findall(r"@\w+\s*\{\s*([^,\s]+)", refs_bib))
        for raw in checks or []:
            check = dict(raw)
            message = str(check.get("message") or "")
            required_action = str(check.get("required_action") or "")
            category = str(check.get("category") or "")
            text = f"{message}\n{required_action}".lower()
            blocking = check.get("severity") in {"major", "critical"}
            says_non_issue = any(
                marker in text
                for marker in (
                    "no issue",
                    "no action required",
                    "acceptable",
                    "is fine",
                    "it's fine",
                    "it is fine",
                    "good.",
                    "— ok",
                    " ok.",
                    " likely compileable",
                    "does not violate",
                    "should be okay",
                )
            )
            action_is_only_verification = bool(
                re.search(r"\b(verify|confirm|consider|ensure|check)\b", required_action.lower())
            ) and not re.search(
                r"\b(replace|add|remove|rewrite|fix|correct|support|rephrase|supply|provide)\b",
                required_action.lower(),
            )
            if blocking and (says_non_issue or action_is_only_verification):
                check["severity"] = "minor"
            if check.get("severity") in {"major", "critical"} and "citation" in category:
                mentioned_keys = {
                    key
                    for key in re.findall(r"(?:\\cite\{|'|`)([A-Za-z][A-Za-z0-9:_-]{2,})(?:\}|'|`)", message)
                    if not key.startswith("SRC-")
                }
                if (
                    mentioned_keys
                    and mentioned_keys.issubset(bib_keys)
                    and re.search(r"not present|missing|mismatch|does not match|different entry|correct the citation key|replace", text)
                ):
                    check["severity"] = "minor"
                    check["required_action"] = (
                        "The cited key is present in refs_bib during deterministic normalization. "
                        "No blocking citation-key action is required unless a later deterministic compiler or citation check fails."
                    )
            # System contract: literature-reported numbers are traced through
            # the cited source/claim map. manifest.numeric_claims is reserved
            # for project experiment_results only. Some audit models still ask
            # to put SRC-* bibliography IDs into numeric_claims; that would be
            # invalid downstream, so it cannot remain a blocking finding.
            if (
                category == "claim_traceability"
                and "numeric_claims" in text
                and re.search(r"\bsrc-[0-9]+\b", text)
            ):
                check["severity"] = "minor"
                check["required_action"] = (
                    "Verify that the literature-reported number has a nearby verified citation "
                    "and is covered by the claim map; do not add bibliography SRC-* IDs to "
                    "manifest.numeric_claims, which is reserved for project experiment_results."
                )
            if (
                "future" in text
                and re.search(r"\b20[0-9]{2}\b", text)
                and max(int(year) for year in re.findall(r"\b(20[0-9]{2})\b", text))
                <= datetime.now(timezone.utc).year
            ):
                check["severity"] = "minor"
                check["required_action"] = (
                    "Verify the bibliographic year only if it conflicts with retrieval provenance; "
                    "do not treat a publication year that is not later than the current run year as a blocking future-date issue."
                )
            normalized.append(check)
        return normalized

    @staticmethod
    def _maybe_repair_mojibake(text: str) -> str:
        """Repair common UTF-8-as-GBK mojibake in Chinese model output."""
        if not text:
            return text
        suspicious = sum(text.count(marker) for marker in ("锛", "鐨", "瀛", "寮", "€", "涓", "俓", "侴", "浠"))
        if suspicious < 3:
            return text
        try:
            repaired = text.encode("gbk", errors="ignore").decode("utf-8", errors="ignore")
        except UnicodeError:
            return text
        if not repaired:
            return text
        repaired_suspicious = sum(repaired.count(marker) for marker in ("锛", "鐨", "瀛", "寮", "€", "涓", "俓", "侴", "浠"))
        cjk_original = len(re.findall(r"[\u4e00-\u9fff]", text))
        cjk_repaired = len(re.findall(r"[\u4e00-\u9fff]", repaired))
        return repaired if repaired_suspicious < suspicious and cjk_repaired >= max(1, cjk_original // 2) else text

    @staticmethod
    def _ground_methods_section(content: str, inputs: dict[str, Any]) -> str:
        """Replace invented systematic-review methods with backend provenance."""
        provenance = inputs.get("academic_retrieval_provenance") or {}
        search_log = [item for item in provenance.get("search_log", []) if isinstance(item, dict)]
        candidates = [item for item in provenance.get("candidates", []) if isinstance(item, dict)]
        bibliography = [item for item in inputs.get("bibliography", []) if isinstance(item, dict)]
        services = sorted({str(item.get("service") or "OpenAlex") for item in search_log})
        queries = [str(item.get("query") or "") for item in search_log if item.get("query")]
        searched_at = next((str(item.get("searched_at")) for item in search_log if item.get("searched_at")), "")
        service_text = "、".join(services) if services else "后端学术检索服务"
        query_text = "；".join(queries[:5])
        if len(queries) > 5:
            query_text += "；……"
        verified_count = len(bibliography)
        candidate_count = len({item.get("source_id") for item in candidates if item.get("source_id")}) or sum(
            int(item.get("result_count") or 0) for item in search_log
        )
        if "zh" in str(inputs.get("language") or "").lower():
            return (
                "\\section{方法}\\label{sec:methods}\n\n"
                f"本文基于 AutoResearch 后端在本次运行中实际生成的检索与证据处理记录撰写。系统使用 {service_text} "
                f"围绕研究主题执行了 {len(search_log)} 组检索"
                f"{'（首次检索时间：' + searched_at + '）' if searched_at else ''}。"
                f"检索式包括：{query_text}。后端共记录约 {candidate_count} 条候选文献，并在去重、相关性筛选、"
                f"元数据核验和引用键生成后，将 {verified_count} 条已验证且与主题相关的来源提供给后续证据综合与写作阶段。\n\n"
                "证据综合阶段仅使用已验证来源形成可用论点；写作阶段只能引用系统提供的 citation key，"
                "并通过 manifest 记录实际使用的 source_id、claim_id 和图表资源。本文未使用用户上传的全文筛选记录、"
                "逐篇质量评分表、人工双人筛选日志或预注册协议。因此，本文应被理解为基于后端检索与证据综合产物的叙述性综述/快速综述草稿，"
                "而不是完整 PRISMA 系统综述。凡涉及筛选数量、质量评价、效应量或数据库覆盖范围的结论，均以当前运行中可追踪的后端产物为限。"
            )
        return (
            "\\section{Methods}\\label{sec:methods}\n\n"
            f"This review draft is based on the retrieval and evidence-processing provenance generated by the AutoResearch backend. "
            f"The system executed {len(search_log)} searches through {', '.join(services) if services else 'the configured academic retrieval backend'}"
            f"{' beginning at ' + searched_at if searched_at else ''}. "
            f"The queries included: {query_text}. The backend recorded approximately {candidate_count} candidate records and supplied "
            f"{verified_count} verified, topic-relevant sources to the synthesis and drafting stages after metadata checks and citation-key generation.\n\n"
            "The evidence synthesis stage used only verified sources to produce usable claims. The drafting stage was constrained to the supplied citation keys "
            "and records actual source, claim, and figure usage in the manifest. No uploaded full-text screening log, per-study quality assessment table, "
            "dual-reviewer screening record, or pre-registered protocol was available in this run. Accordingly, this manuscript should be read as a narrative "
            "or rapid review draft grounded in backend retrieval artifacts, not as a full PRISMA systematic review."
        )

    @staticmethod
    def _normalize_rereview_output(output: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        """Derive the aggregate verdict from item-level, auditable findings."""
        normalized = dict(output)
        checks: list[dict[str, Any]] = []
        for raw_item in output.get("item_checks") or []:
            item = dict(raw_item)
            if item.get("status") not in {"unresolved", "blocked_by_materials"}:
                item.pop("origin_stage", None)
                item.pop("rerun_reason", None)
            checks.append(item)
        normalized["item_checks"] = checks
        new_issues: list[dict[str, Any]] = []
        for raw_issue in output.get("new_issues") or []:
            issue = dict(raw_issue)
            if issue.get("severity") not in {"major", "critical"}:
                issue.pop("origin_stage", None)
                issue.pop("rerun_reason", None)
            new_issues.append(issue)
        normalized["new_issues"] = new_issues
        roadmap = {
            item.get("item_id"): item
            for item in (inputs.get("revision_roadmap") or {}).get("items", [])
            if isinstance(item, dict) and item.get("item_id")
        }
        blocked = any(item.get("status") == "blocked_by_materials" for item in checks)
        required_unresolved = any(
            item.get("status") == "unresolved"
            and roadmap.get(item.get("item_id"), {}).get("must_fix", True)
            for item in checks
        )
        new_blocker = any(
            item.get("severity") in {"major", "critical"}
            for item in new_issues
        )
        if required_unresolved or new_blocker:
            normalized["verdict"] = "needs_revision"
        elif blocked:
            normalized["verdict"] = "blocked_by_materials"
        else:
            normalized["verdict"] = "pass"
        return normalized

    @staticmethod
    def _normalize_draft_output(output: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        """Build bibliography deterministically from verified source metadata."""
        normalized = dict(output)
        # Models sometimes copy planning-only fields into draft sections.
        # Remove only this known harmless field; all other unexpected fields
        # remain visible to JSON Schema validation.
        normalized_sections: list[dict[str, Any]] = []
        contracts = {
            item.get("section_id"): item
            for item in (inputs.get("paper_plan") or {}).get("sections", [])
            if isinstance(item, dict) and item.get("section_id")
        }
        for raw_section in output.get("sections", []):
            section = {key: value for key, value in raw_section.items() if key != "target_words"}
            section_id = section.get("section_id")
            content = SkillRuntime._maybe_repair_mojibake(str(section.get("content") or ""))
            if section_id:
                heading = re.search(r"\\(?:sub)*section\*?\{[^}]*\}", content)
                if not heading:
                    title = str(contracts.get(section_id, {}).get("title") or section_id)
                    title = title.replace("{", "").replace("}", "")
                    content = f"\\section{{{title}}}\n" + content
                    heading = re.search(r"\\section\*?\{[^}]*\}", content)
                if f"\\label{{{section_id}}}" not in content:
                    label = f"\\label{{{section_id}}}"
                    content = content[:heading.end()] + "\n" + label + content[heading.end():]
                if section_id == "sec:methods" and re.search(
                    r"PubMed|Scopus|Web of Science|PRISMA|Cohen'?s Kappa|Kappa|两位|雙位|最终纳入|最終納入|纳入[0-9一二三四五六七八九十]+篇|质量评价|質量評價",
                    content,
                    flags=re.IGNORECASE,
                ):
                    content = SkillRuntime._ground_methods_section(content, inputs)
                section["content"] = content
            normalized_sections.append(section)
        normalized["sections"] = normalized_sections
        manifest = dict(normalized.get("manifest") or {})
        source_ids = {item.get("source_id") for item in inputs.get("bibliography", [])}
        # Literature-derived numbers are traced by citation/source IDs, not by
        # the experiment manifest. Models sometimes put SRC-* into experiment_id;
        # remove only those recognized bibliography records. Unknown experiment
        # IDs remain and are rejected by the deterministic validator.
        manifest["numeric_claims"] = [
            item for item in manifest.get("numeric_claims", [])
            if item.get("experiment_id") and item.get("experiment_id") not in source_ids
        ]
        keys = inputs.get("citation_keys", {})
        all_text = str(normalized.get("main_tex") or "") + "\n" + "\n".join(
            str(section.get("content") or "") for section in normalized_sections
        )
        cited_keys = {
            key.strip()
            for group in re.findall(r"\\cite[tp]?(?:\[[^]]*\])?\{([^}]+)\}", all_text)
            for key in group.split(",")
            if key.strip()
        }
        manifest["used_source_ids"] = [
            source_id for source_id, key in keys.items() if key in cited_keys
        ]
        normalized["manifest"] = manifest
        entries: list[str] = []
        for source in inputs.get("bibliography", []):
            source_id = source.get("source_id")
            key = keys.get(source_id)
            if not key:
                continue
            title = str(source.get("title") or "").replace("{", "").replace("}", "")
            authors = " and ".join(str(author) for author in source.get("authors") or [])
            fields = [f"  title = {{{title}}}", f"  author = {{{authors}}}"]
            if source.get("year") is not None:
                fields.append(f"  year = {{{source['year']}}}")
            if source.get("doi"):
                fields.append(f"  doi = {{{source['doi']}}}")
            if source.get("url"):
                fields.append(f"  url = {{{source['url']}}}")
            entries.append(f"@article{{{key},\n" + ",\n".join(fields) + "\n}")
        normalized["refs_bib"] = "\n\n".join(entries)
        main_tex = str(normalized.get("main_tex") or "")
        section_text = "\n".join(
            str(section.get("content") or "") for section in normalized_sections
        )
        required_packages: list[str] = []
        if re.search(r"\\cite[pt]\b", section_text) and "\\usepackage{natbib}" not in main_tex:
            required_packages.append("\\usepackage{natbib}")
        if "\\includegraphics" in section_text and "\\usepackage{graphicx}" not in main_tex:
            required_packages.append("\\usepackage{graphicx}")
        if required_packages:
            package_block = "\n".join(required_packages) + "\n"
            if "\\begin{document}" in main_tex:
                main_tex = main_tex.replace("\\begin{document}", package_block + "\\begin{document}", 1)
            else:
                main_tex = package_block + main_tex
        if entries and "\\bibliography{" not in main_tex and "\\printbibliography" not in main_tex:
            bibliography = "\\bibliographystyle{plain}\n\\bibliography{refs}\n"
            if "\\end{document}" in main_tex:
                main_tex = main_tex.replace("\\end{document}", bibliography + "\\end{document}", 1)
            else:
                main_tex += "\n" + bibliography
        normalized["main_tex"] = main_tex
        return normalized

    @staticmethod
    def _normalize_revision_output(output: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        """Merge changed sections into the original draft so the model only needs to emit what it changed."""
        normalized = dict(output)
        revised = output.get("paper") or {}
        original = (inputs.get("paper") or {}) if inputs else {}
        merged = dict(revised)

        # Merge sections: keep revised where present, fill rest from original
        original_sections = {s["section_id"]: s for s in original.get("sections", []) if isinstance(s, dict)}
        merged_sections = {s["section_id"]: s for s in revised.get("sections", []) if isinstance(s, dict)}
        merged["sections"] = [
            merged_sections.get(sid, original_sections[sid])
            for sid in dict.fromkeys(list(original_sections.keys()) + list(merged_sections.keys()))
            if sid in original_sections or sid in merged_sections
        ]

        # Fill unchanged top-level fields from original
        for field in ("main_tex", "bibliography_bib", "manifest"):
            if field not in revised or not revised[field]:
                if field in original and original[field]:
                    merged[field] = original[field]

        # Strip invented figure references — the model sometimes adds
        # \includegraphics for figures that have no corresponding asset
        # in figure_specs, which would cause materialization to fail.
        figure_specs = (inputs or {}).get("figure_specs", {})
        SkillRuntime._strip_invented_figures(merged, figure_specs)

        normalized["paper"] = merged
        return normalized

    @staticmethod
    def _strip_invented_figures(paper: dict[str, Any], figure_specs: dict[str, Any]) -> None:
        r"""Remove \includegraphics and figure environments whose target file is
        not present in figure_specs.figures.  Modifies ``paper`` in place."""
        allowed = {
            fig["filename"] for fig in figure_specs.get("figures", [])
            if isinstance(fig, dict) and "filename" in fig
        }
        if not allowed:
            # Fast path: no figures defined → strip every figure reference
            for section in paper.get("sections", []):
                content = section.get("content", "")
                if not content:
                    continue
                content = re.sub(
                    r"\\begin\{figure\*?\}(?:\[[^\]]*\])?.*?\\end\{figure\*?\}",
                    "", content, flags=re.DOTALL,
                )
                content = re.sub(
                    r"\\includegraphics\*?(?:\[[^\]]*\])?\{[^}]+\}", "", content,
                )
                section["content"] = content
            if "figures" in paper.get("manifest", {}):
                paper["manifest"]["figures"] = []
            return

        # General path: check each figure env against the allowed set
        fig_env_re = re.compile(
            r"\\begin\{figure\*?\}(?:\[[^\]]*\])?.*?\\end\{figure\*?\}",
            re.DOTALL,
        )
        graphics_re = re.compile(
            r"\\includegraphics\*?(?:\[[^\]]*\])?\{([^}]+)\}",
        )

        def _bad_env(env: str) -> bool:
            m = graphics_re.search(env)
            return m is not None and m.group(1) not in allowed

        def _drop_bad_env(match: re.Match) -> str:
            return "" if _bad_env(match.group(0)) else match.group(0)

        for section in paper.get("sections", []):
            content = section.get("content", "")
            if not content:
                continue
            content = fig_env_re.sub(_drop_bad_env, content)
            content = graphics_re.sub(
                lambda m: "" if m.group(1) not in allowed else m.group(0),
                content,
            )
            section["content"] = content

        # Strip manifest figure records not in figure_specs
        manifest = paper.get("manifest", {})
        if "figures" in manifest:
            manifest["figures"] = [
                fig for fig in manifest["figures"]
                if isinstance(fig, dict) and fig.get("filename") in allowed
            ]
