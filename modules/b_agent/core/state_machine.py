"""论文流水线状态机。

状态变化只能通过本模块发生；每次变化都会同时持久化状态并追加审计事件。
"""

from __future__ import annotations

from collections.abc import Iterable

from .artifacts import ArtifactStore
from .models import RunEvent, RunState, RunStatus, Stage


FORWARD: dict[Stage, Stage | None] = {
    Stage.INTAKE: Stage.RESEARCH_FRAMING,
    Stage.RESEARCH_FRAMING: Stage.EVIDENCE_COLLECTION,
    Stage.EVIDENCE_COLLECTION: Stage.EVIDENCE_SYNTHESIS,
    Stage.EVIDENCE_SYNTHESIS: Stage.PAPER_PLANNING,
    Stage.PAPER_PLANNING: Stage.DRAFTING,
    Stage.DRAFTING: Stage.INTEGRITY_AUDIT,
    Stage.INTEGRITY_AUDIT: Stage.REVIEW,
    Stage.REVIEW: Stage.REVISION,
    Stage.REVISION: Stage.RE_REVIEW,
    Stage.RE_REVIEW: Stage.FINAL_AUDIT,
    Stage.FINAL_AUDIT: Stage.HANDOFF_TO_C,
    Stage.HANDOFF_TO_C: None,
}

# 每个阶段失败后允许回退到上一阶段，避免原地重试死循环。
_STAGES = list(Stage)
FAILURE_ROUTES: dict[Stage, tuple[Stage, ...]] = {
    stage: (_STAGES[_STAGES.index(stage) - 1],)
    for stage in _STAGES[1:]  # INTAKE 没有上一阶段
}

# ARS-compatible checkpoint policy: every substantive deliverable is shown to
# the user before downstream work consumes it. INTAKE has no model deliverable;
# HANDOFF_TO_C is already the terminal, explicitly audited output.
APPROVAL_GATES = set(Stage) - {Stage.INTAKE, Stage.HANDOFF_TO_C}
ACTIVE_STATUSES = {RunStatus.READY, RunStatus.RETRY_PENDING}

# Latest-version pointers at or after a rerun target must be invalidated.  The
# immutable version files remain on disk for audit/history, but downstream
# stages may not consume them as if they belonged to the new execution branch.
ARTIFACT_STAGE: dict[str, Stage] = {
    "research_brief": Stage.RESEARCH_FRAMING,
    "literature_search_plan": Stage.EVIDENCE_COLLECTION,
    "academic_retrieval_provenance": Stage.EVIDENCE_COLLECTION,
    "literature_search": Stage.EVIDENCE_COLLECTION,
    "bibliography": Stage.EVIDENCE_COLLECTION,
    "evidence_synthesis": Stage.EVIDENCE_SYNTHESIS,
    "paper_plan": Stage.PAPER_PLANNING,
    "figure_specs": Stage.PAPER_PLANNING,
    "figure_assets": Stage.PAPER_PLANNING,
    "paper_draft": Stage.DRAFTING,
    "integrity_report": Stage.INTEGRITY_AUDIT,
    "review_report": Stage.REVIEW,
    "revision_roadmap": Stage.REVIEW,
    "revised_paper": Stage.REVISION,
    "rereview_report": Stage.RE_REVIEW,
    "compile_report": Stage.FINAL_AUDIT,
    "final_audit": Stage.FINAL_AUDIT,
    "handoff_to_c": Stage.HANDOFF_TO_C,
}


class InvalidTransition(ValueError):
    pass


class StateMachine:
    def __init__(self, store: ArtifactStore, run_id: str):
        self.store = store
        self.run_id = run_id

    @property
    def state(self) -> RunState:
        return self.store.load_state(self.run_id)

    def start_stage(self) -> RunState:
        state = self.state
        self._require_status(state, ACTIVE_STATUSES, "开始阶段")
        state.status = RunStatus.RUNNING
        state.blocked_reason = None
        state.stage_attempts[state.current_stage] = state.stage_attempts.get(state.current_stage, 0) + 1
        return self._commit(state, "stage_started", {"attempt": state.stage_attempts[state.current_stage]})

    def begin_validation(self) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.RUNNING}, "进入验证")
        state.status = RunStatus.VALIDATING
        return self._commit(state, "validation_started")

    def pass_stage(self) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.RUNNING, RunStatus.VALIDATING}, "通过阶段")
        completed = state.current_stage
        if completed not in state.completed_stages:
            state.completed_stages.append(completed)

        if completed == state.target_stage or FORWARD[completed] is None:
            state.status = RunStatus.COMPLETED
            state.pending_next_stage = None
            return self._commit(state, "run_completed")

        next_stage = FORWARD[completed]
        if completed in APPROVAL_GATES:
            state.status = RunStatus.WAITING_HUMAN_APPROVAL
            state.pending_next_stage = next_stage
            return self._commit(state, "human_approval_requested", {"next_stage": next_stage.value})

        state.current_stage = next_stage
        state.status = RunStatus.READY
        return self._commit(state, "stage_passed", {"completed_stage": completed.value})

    def approve(self, feedback: str | None = None) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.WAITING_HUMAN_APPROVAL}, "人工批准")
        if state.pending_next_stage is None:
            raise InvalidTransition("没有等待批准的下一阶段")
        approved_stage = state.current_stage
        state.current_stage = state.pending_next_stage
        state.pending_next_stage = None
        state.status = RunStatus.READY
        return self._commit(
            state,
            "human_approval_granted",
            {"approved_stage": approved_stage.value, "feedback": feedback},
        )

    def reject(self, target_stage: Stage, feedback: str) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.WAITING_HUMAN_APPROVAL}, "人工退回")
        if not feedback.strip():
            raise ValueError("人工退回必须提供修改意见")
        completed = state.current_stage
        if list(Stage).index(target_stage) > list(Stage).index(completed):
            raise InvalidTransition("退回阶段不能晚于当前检查点阶段")
        state.current_stage = target_stage
        state.status = RunStatus.RETRY_PENDING
        state.pending_next_stage = None
        state.blocked_reason = feedback.strip()
        self._invalidate_from(state, target_stage)
        return self._commit(
            state,
            "human_approval_rejected",
            {
                "rejected_stage": completed.value,
                "target_stage": target_stage.value,
                "feedback": feedback.strip(),
            },
        )

    def block_by_materials(self, missing_material_ids: Iterable[str], reason: str = "缺少必需材料") -> RunState:
        state = self.state
        self._require_status(
            state,
            {RunStatus.READY, RunStatus.RUNNING, RunStatus.VALIDATING, RunStatus.RETRY_PENDING},
            "材料阻断",
        )
        missing = list(dict.fromkeys(missing_material_ids))
        if not missing:
            raise ValueError("材料阻断必须提供至少一个 material_id")
        state.status = RunStatus.BLOCKED_BY_MATERIALS
        state.blocked_reason = reason
        return self._commit(state, "materials_required", {"missing_materials": missing})

    def resume(self) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.BLOCKED_BY_MATERIALS, RunStatus.PAUSED}, "恢复运行")
        previous = state.status
        state.status = RunStatus.READY
        state.blocked_reason = None
        return self._commit(state, "run_resumed", {"previous_status": previous.value})

    def pause(self, reason: str | None = None) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.READY, RunStatus.RUNNING, RunStatus.RETRY_PENDING}, "暂停运行")
        state.status = RunStatus.PAUSED
        state.blocked_reason = reason
        return self._commit(state, "run_paused", {"reason": reason})

    def fail_stage(self, reason: str) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.RUNNING, RunStatus.VALIDATING}, "标记失败")
        state.status = RunStatus.FAILED
        state.blocked_reason = reason
        return self._commit(state, "stage_failed", {"reason": reason})

    def retry(self, target_stage: Stage | None = None) -> RunState:
        state = self.state
        self._require_status(state, {RunStatus.FAILED}, "安排重试")
        target = target_stage or state.current_stage
        allowed = {state.current_stage, *FAILURE_ROUTES.get(state.current_stage, ())}
        if target not in allowed:
            choices = ", ".join(stage.value for stage in allowed)
            raise InvalidTransition(f"{state.current_stage.value} 失败后只能重试: {choices}")
        previous = state.current_stage
        state.current_stage = target
        state.status = RunStatus.RETRY_PENDING
        state.blocked_reason = None
        state.pending_next_stage = None
        self._invalidate_from(state, target)
        return self._commit(state, "retry_scheduled", {"failed_stage": previous.value, "target_stage": target.value})

    def rerun_from(self, target_stage: Stage, reason: str) -> RunState:
        state = self.state
        self._require_status(
            state,
            {RunStatus.READY, RunStatus.PAUSED, RunStatus.COMPLETED, RunStatus.FAILED},
            "局部重跑",
        )
        if list(Stage).index(target_stage) > list(Stage).index(state.target_stage):
            raise InvalidTransition("重跑阶段不能晚于目标阶段")
        state.current_stage = target_stage
        state.status = RunStatus.RETRY_PENDING
        state.blocked_reason = None
        state.pending_next_stage = None
        self._invalidate_from(state, target_stage)
        return self._commit(state, "partial_rerun_scheduled", {"target_stage": target_stage.value, "reason": reason})

    @staticmethod
    def _invalidate_from(state: RunState, target: Stage) -> None:
        target_index = list(Stage).index(target)
        state.completed_stages = [stage for stage in state.completed_stages if list(Stage).index(stage) < target_index]
        state.artifact_versions = {
            name: version for name, version in state.artifact_versions.items()
            if name != "human_checkpoint"
            and list(Stage).index(ARTIFACT_STAGE.get(name, Stage.HANDOFF_TO_C)) < target_index
        }
        if list(Stage).index(target) < list(Stage).index(Stage.REVISION):
            state.revision_round = 0

    @staticmethod
    def _require_status(state: RunState, allowed: set[RunStatus], action: str) -> None:
        if state.status not in allowed:
            values = ", ".join(sorted(item.value for item in allowed))
            raise InvalidTransition(f"状态 {state.status.value} 不能{action}；允许状态: {values}")

    def _commit(self, state: RunState, event_type: str, details: dict | None = None) -> RunState:
        self.store.save_state(state)
        self.store.append_event(
            RunEvent(
                event_type=event_type,
                run_id=state.run_id,
                stage=state.current_stage,
                status=state.status,
                details=details or {},
            )
        )
        return state
