"""Provider 稳定协议。

具体厂商适配器只负责把厂商请求/响应转换为这里的模型；上层不得接触厂商格式。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProviderError(RuntimeError):
    """可归因于模型调用或响应归一化的错误。"""

    def __init__(self, message: str, *, retryable: bool = False, provider: str | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.provider = provider


class ToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str | None = None
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)


class LLMCall(BaseModel):
    """传给任意 Provider 的统一调用对象。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    system_prompt: str = ""
    messages: tuple[dict[str, Any], ...] = ()
    output_schema: dict[str, Any] | None = None
    tools: tuple[ToolDefinition, ...] = ()
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_prompt_content(self) -> "LLMCall":
        if not self.system_prompt.strip() and not self.messages:
            raise ValueError("system_prompt 和 messages 不能同时为空")
        return self


class LLMResponse(BaseModel):
    """所有厂商响应必须归一化成此结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = ""
    structured_output: dict[str, Any] | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    model: str
    provider: str
    usage: Usage = Field(default_factory=Usage)
    finish_reason: str = "unknown"
    request_id: str | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...

    async def call(self, request: LLMCall) -> LLMResponse: ...

