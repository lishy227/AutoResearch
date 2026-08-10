"""B 组模型无关论文技能流水线。

推荐使用 ``run_async``（asyncio 原生，供 /api/b/* run API 与 b_run_svc 使用）；
``run`` 为同步兼容入口（当前无调用方，保留给脚本/测试用）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from .providers import FunctionProvider, LLMProvider
from .retrieval import AcademicRetriever
from .service import BAgentService


async def run_async(
    paper_dir: str,
    *,
    provider: LLMProvider | None = None,
    llm_call: Callable | None = None,
    progress: Callable | None = None,
    run_id: str | None = None,
    auto_approve: bool | None = None,
    compile_fn: Callable | None = None,
    academic_retriever: AcademicRetriever | None = None,
    checkpoint_action: str | None = None,
    checkpoint_feedback: str | None = None,
    checkpoint_target_stage=None,
    checkpoint_signal=None,
) -> dict:
    """运行或恢复 B 流水线；``provider`` 与 ``llm_call`` 二选一。

    ``checkpoint_signal``：asyncio.Event，抵达人工检查点时等待于此而不退出任务；
    由 API 路由（批准/退回）触发 signal.set() 唤醒。
    """
    if provider is not None and llm_call is not None:
        raise ValueError("provider 与 llm_call 只能传入一个")
    if provider is None:
        if llm_call is None:
            return {
                "status": "provider_required",
                "message": "B 流水线需要传入模型无关的 provider 或 llm_call(request)",
            }
        provider = FunctionProvider(llm_call)
    return await BAgentService(
        paper_dir,
        provider,
        progress=progress,
        run_id=run_id,
        auto_approve=auto_approve,
        compile_fn=compile_fn,
        academic_retriever=academic_retriever,
        checkpoint_action=checkpoint_action,
        checkpoint_feedback=checkpoint_feedback,
        checkpoint_target_stage=checkpoint_target_stage,
        checkpoint_signal=checkpoint_signal,
    ).run()


def run(
    paper_dir: str,
    progress: Callable | None = None,
    *,
    provider: LLMProvider | None = None,
    llm_call: Callable | None = None,
    run_id: str | None = None,
    auto_approve: bool | None = None,
    compile_fn: Callable | None = None,
    academic_retriever: AcademicRetriever | None = None,
    checkpoint_action: str | None = None,
    checkpoint_feedback: str | None = None,
    checkpoint_target_stage=None,
    checkpoint_signal=None,
) -> dict:
    """现有 ``run(paper_dir, progress)`` 的同步兼容入口。"""
    return asyncio.run(
        run_async(
            paper_dir,
            provider=provider,
            llm_call=llm_call,
            progress=progress,
            run_id=run_id,
            auto_approve=auto_approve,
            compile_fn=compile_fn,
            academic_retriever=academic_retriever,
            checkpoint_action=checkpoint_action,
            checkpoint_feedback=checkpoint_feedback,
            checkpoint_target_stage=checkpoint_target_stage,
            checkpoint_signal=checkpoint_signal,
        )
    )


__all__ = ["BAgentService", "run", "run_async"]
