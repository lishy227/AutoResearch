"""把用户传入的 ``llm_call()`` 包装为标准 Provider。"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from .base import LLMCall, LLMResponse, ProviderError, Usage


RawResult = LLMResponse | str | Mapping[str, Any]
LLMCallFn = Callable[[LLMCall], RawResult | Awaitable[RawResult]]


class FunctionProvider:
    """最小接入点：调用者只需传入一个同步或异步 ``llm_call(request)``。"""

    def __init__(self, llm_call: LLMCallFn, *, name: str = "function", default_model: str = "unspecified"):
        if not callable(llm_call):
            raise TypeError("llm_call 必须可调用")
        self._llm_call = llm_call
        self._name = name
        self.default_model = default_model

    @property
    def name(self) -> str:
        return self._name

    async def call(self, request: LLMCall) -> LLMResponse:
        try:
            result = self._llm_call(request)
            if inspect.isawaitable(result):
                result = await result
            return self._normalize(result, request)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(str(exc), retryable=True, provider=self.name) from exc

    def _normalize(self, result: RawResult, request: LLMCall) -> LLMResponse:
        if isinstance(result, LLMResponse):
            return result
        if isinstance(result, str):
            return LLMResponse(text=result, model=request.model or self.default_model, provider=self.name)
        if not isinstance(result, Mapping):
            raise ProviderError(
                f"llm_call 返回了不支持的类型: {type(result).__name__}",
                provider=self.name,
            )

        data = dict(result)
        # 允许轻量函数直接返回扁平 token 字段，同时对外仍保持统一 Usage。
        if "usage" not in data:
            data["usage"] = Usage(
                input_tokens=data.pop("input_tokens", 0),
                output_tokens=data.pop("output_tokens", 0),
            )
        data.setdefault("model", request.model or self.default_model)
        data.setdefault("provider", self.name)
        try:
            return LLMResponse.model_validate(data)
        except Exception as exc:
            raise ProviderError(f"无法归一化 llm_call 响应: {exc}", provider=self.name) from exc

