"""跨 Provider、Scheduler 和 Skill Runtime 共用的领域模型。"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Stage(str, Enum):
    INTAKE = "INTAKE"
    RESEARCH_FRAMING = "RESEARCH_FRAMING"
    EVIDENCE_COLLECTION = "EVIDENCE_COLLECTION"
    EVIDENCE_SYNTHESIS = "EVIDENCE_SYNTHESIS"
    PAPER_PLANNING = "PAPER_PLANNING"
    DRAFTING = "DRAFTING"
    INTEGRITY_AUDIT = "INTEGRITY_AUDIT"
    REVIEW = "REVIEW"
    REVISION = "REVISION"
    RE_REVIEW = "RE_REVIEW"
    FINAL_AUDIT = "FINAL_AUDIT"
    HANDOFF_TO_C = "HANDOFF_TO_C"


class RunStatus(str, Enum):
    PENDING = "pending"
    BLOCKED_BY_MATERIALS = "blocked_by_materials"
    WAITING_HUMAN_APPROVAL = "waiting_human_approval"
    READY = "ready"
    RUNNING = "running"
    VALIDATING = "validating"
    PASSED = "passed"
    FAILED = "failed"
    RETRY_PENDING = "retry_pending"
    SKIPPED = "skipped"
    COMPLETED = "completed"
    PAUSED = "paused"


class EntryMode(str, Enum):
    FROM_TOPIC = "from_topic"
    FROM_RESEARCH_QUESTION = "from_research_question"
    FROM_MATERIALS = "from_materials"
    FROM_LITERATURE = "from_literature"
    FROM_OUTLINE = "from_outline"
    FROM_DRAFT = "from_draft"
    FROM_REVIEWS = "from_reviews"
    RESUME = "resume"


class PaperType(str, Enum):
    CONCEPTUAL = "conceptual"
    REVIEW = "review"
    EMPIRICAL = "empirical"


class MaterialRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material_id: str
    kind: str
    path: str | None = None
    description: str | None = None


class PaperRequest(BaseModel):
    """兼容旧 request.json，同时提供新流水线所需的显式字段。"""

    model_config = ConfigDict(extra="allow")

    topic: str = ""
    research_question: str = ""
    outline: str = ""
    draft_path: str | None = None
    literature_path: str | None = None
    review_paths: list[str] = Field(default_factory=list)
    materials: list[MaterialRef] = Field(default_factory=list)
    entry_mode: EntryMode | None = None
    paper_type: PaperType = PaperType.CONCEPTUAL
    target_stage: Stage = Stage.HANDOFF_TO_C
    language: str = "zh-CN"
    target_venue: str | None = None
    ref_domains: list[str] = Field(default_factory=list)
    ref_count: int = Field(default=10, ge=0)
    target_words: int = Field(default=6000, ge=500)
    word_budget_min_ratio: float = Field(default=0.80, ge=0.50, le=1.0)
    word_budget_max_ratio: float = Field(default=1.15, ge=1.0, le=1.50)
    constraints: str = ""
    intent: str = ""
    mode: Literal["append", "overwrite"] = "append"
    allow_web_search: bool = False
    experiment_data_paths: list[str] = Field(default_factory=list)
    methodology: str | None = None
    research_subjects: str | None = None
    ethics_approval: str | None = None
    auto_approve: bool = False
    max_revision_rounds: int = Field(default=2, ge=1, le=10)

    @model_validator(mode="after")
    def require_a_starting_point(self) -> "PaperRequest":
        if not any(
            [
                self.topic.strip(),
                self.research_question.strip(),
                self.outline.strip(),
                self.draft_path,
                self.literature_path,
                self.review_paths,
                self.materials,
            ]
        ):
            raise ValueError("至少需要主题、研究问题、材料、大纲、草稿或评审意见之一")
        if self.word_budget_min_ratio > self.word_budget_max_ratio:
            raise ValueError("word_budget_min_ratio 不能大于 word_budget_max_ratio")
        return self


class MaterialGap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material_id: str
    reason: str
    required_for: list[str] = Field(default_factory=list)
    accepted_formats: list[str] = Field(default_factory=list)
    can_be_retrieved_automatically: bool = False


class IntakePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_type: PaperType
    target_stage: Stage
    entry_mode: EntryMode
    required_materials: list[str] = Field(default_factory=list)
    missing_materials: list[MaterialGap] = Field(default_factory=list)
    execution_plan: list[Stage] = Field(default_factory=list)


class RunState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    current_stage: Stage = Stage.INTAKE
    target_stage: Stage = Stage.HANDOFF_TO_C
    status: RunStatus = RunStatus.PENDING
    completed_stages: list[Stage] = Field(default_factory=list)
    blocked_reason: str | None = None
    pending_next_stage: Stage | None = None
    revision_round: int = Field(default=0, ge=0)
    stage_attempts: dict[Stage, int] = Field(default_factory=dict)
    artifact_versions: dict[str, int] = Field(default_factory=dict)
    started_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class RunEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: str
    run_id: str
    stage: Stage
    status: RunStatus
    timestamp: datetime = Field(default_factory=utc_now)
    details: dict[str, Any] = Field(default_factory=dict)
