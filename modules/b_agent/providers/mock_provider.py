"""可脚本化 Mock Provider，用于 Runtime、Scheduler 和技能的确定性测试。"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

from .base import LLMCall, LLMResponse, ProviderError
from .function_provider import FunctionProvider, RawResult


class MockProvider:
    def __init__(self, responses: Iterable[RawResult | Exception] = (), *, name: str = "mock"):
        self._name = name
        self._responses = deque(responses)
        self.calls: list[LLMCall] = []

    @property
    def name(self) -> str:
        return self._name

    def enqueue(self, response: RawResult | Exception) -> None:
        self._responses.append(response)

    async def call(self, request: LLMCall) -> LLMResponse:
        self.calls.append(request)
        if not self._responses:
            raise ProviderError("MockProvider 没有剩余响应", provider=self.name)
        response = self._responses.popleft()
        if isinstance(response, Exception):
            raise response
        return FunctionProvider(lambda _: response, name=self.name, default_model="mock-model")._normalize(
            response, request
        )

    def assert_drained(self) -> None:
        if self._responses:
            raise AssertionError(f"仍有 {len(self._responses)} 个 Mock 响应未消费")

