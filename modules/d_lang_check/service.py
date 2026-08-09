"""
service.py — LanguageService 抽象接口（DeepSeek 重构后精简版）

2026-08 重构：Writefull 方向废弃，D 组 6 大能力全部由 DeepSeek 驱动。
本文件仅保留 LanguageService ABC + ServiceError，供 MockService（离线测试）使用。

配置方式 (环境变量):
  D_LANG_SERVICE=llm   默认：DeepSeek 驱动（capabilities.py，不走本接口）
  D_LANG_SERVICE=mock  离线/测试：MockService（实现本接口，固定示例数据）

依赖隔离: 上层只调 run()，不直接依赖本接口；MockService 是唯一实现。
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from .models import LanguageFeedbackResponse

logger = logging.getLogger("autoresearch.d_lang_check.service")


class LanguageService(ABC):
    """语言检查服务抽象接口（当前唯一实现: MockService）。

    真实路径（DeepSeek）由 capabilities.check_language 承担，不实现此接口。
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """服务标识名称，用于日志和调试。"""
        ...

    @abstractmethod
    def check_language(
        self,
        text: str,
        focus: list[str] | None = None,
        context: str = "",
        intent: str = "",
    ) -> LanguageFeedbackResponse:
        """调用语言检查服务。

        Args:
            text:    待检查的文本（LaTeX 源码）
            focus:   检查维度列表，空=全查
            context: 框架组装的上下文包 (L1-L5)
            intent:  用户补充意图

        Returns:
            LanguageFeedbackResponse: 包含 suggestions 列表 + 质量评分

        Raises:
            ServiceError: API 调用失败时抛出（上层负责降级）
        """
        ...

    @abstractmethod
    def health_check(self) -> dict:
        """健康检查: 服务是否可用。

        Returns:
            {"status": "ok"|"degraded"|"unavailable", "message": "...", "quota_remaining": int|None}
        """
        ...


class ServiceError(Exception):
    """语言服务异常。"""
    def __init__(self, message: str, code: str = "SERVICE_ERROR", status: int = 500):
        super().__init__(message)
        self.code = code
        self.status = status
