from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..core.models import Stage


class RetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_attempts: int = Field(default=1, ge=1, le=10)


class SkillManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str = Field(min_length=1)
    stage: Stage
    agent_role: str = Field(min_length=1)
    input_contract: str
    output_contract: str
    required_capabilities: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    validators: tuple[str, ...] = ()
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    artifact_name: str
    system_prompt: str | None = None


class SkillDefinition(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    manifest: SkillManifest
    root: Path
    instructions: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    system_prompt: str = ""

    @property
    def id(self) -> str:
        return self.manifest.id


class RunContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    stage: Stage
    capabilities: frozenset[str] = frozenset()
    model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SkillStatus(str, Enum):
    PASSED = "passed"
    BLOCKED = "blocked"
    FAILED = "failed"
    SKIPPED = "skipped"


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    validator: str
    message: str
    path: str = ""


class SkillResult(BaseModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    skill_id: str
    status: SkillStatus
    output: dict[str, Any] | None = None
    artifact_path: Path | None = None
    issues: list[ValidationIssue] = Field(default_factory=list)
    call_id: str | None = None


class SkillExecutionError(RuntimeError):
    pass
