"""模型无关的技能任务调度器。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .runtime import RunContext, SkillResult, SkillRuntime, SkillStatus, ValidationIssue


class SkillTask(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    skill_id: str
    inputs: dict[str, Any]
    context: RunContext
    dependencies: tuple[str, ...] = ()
    timeout_seconds: float = Field(default=120.0, gt=0)
    max_attempts: int | None = Field(default=None, ge=1, le=10)


class TaskExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    attempts: int
    result: SkillResult


class ScheduleResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: dict[str, TaskExecution]

    @property
    def passed(self) -> bool:
        return bool(self.tasks) and all(item.result.status == SkillStatus.PASSED for item in self.tasks.values())


class ScheduleError(ValueError):
    pass


class AgentScheduler:
    def __init__(self, runtime: SkillRuntime, *, max_concurrency: int = 4, retry_delay_seconds: float = 0):
        if max_concurrency < 1:
            raise ValueError("max_concurrency 必须大于 0")
        if retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds 不能为负数")
        self.runtime = runtime
        self.max_concurrency = max_concurrency
        self.retry_delay_seconds = retry_delay_seconds

    async def run_serial(self, tasks: Iterable[SkillTask], *, stop_on_failure: bool = True) -> ScheduleResult:
        ordered = self._validate_unique(list(tasks))
        results: dict[str, TaskExecution] = {}
        for task in ordered:
            dependency_failure = self._dependency_failure(task, results)
            if dependency_failure:
                results[task.task_id] = self._skipped(task, dependency_failure)
                continue
            execution = await self._execute(task)
            results[task.task_id] = execution
            if stop_on_failure and execution.result.status != SkillStatus.PASSED:
                for remaining in ordered[len(results) :]:
                    results[remaining.task_id] = self._skipped(remaining, f"前序任务 {task.task_id} 未通过")
                break
        return ScheduleResult(tasks=results)

    async def run_parallel(self, tasks: Iterable[SkillTask]) -> ScheduleResult:
        ordered = self._validate_unique(list(tasks))
        for task in ordered:
            if task.dependencies:
                raise ScheduleError("run_parallel 不接受依赖；有依赖时使用 run_graph")
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def limited(task: SkillTask) -> TaskExecution:
            async with semaphore:
                return await self._execute(task)

        executions = await asyncio.gather(*(limited(task) for task in ordered))
        return ScheduleResult(tasks={item.task_id: item for item in executions})

    async def run_graph(self, tasks: Iterable[SkillTask]) -> ScheduleResult:
        ordered = self._validate_unique(list(tasks))
        by_id = {task.task_id: task for task in ordered}
        self._validate_graph(by_id)
        pending = set(by_id)
        results: dict[str, TaskExecution] = {}
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def limited(task: SkillTask) -> TaskExecution:
            async with semaphore:
                return await self._execute(task)

        while pending:
            ready_ids = [
                task.task_id
                for task in ordered
                if task.task_id in pending and set(task.dependencies).issubset(results)
            ]
            if not ready_ids:
                raise ScheduleError("依赖图存在环")
            runnable: list[SkillTask] = []
            for task_id in ready_ids:
                task = by_id[task_id]
                failure = self._dependency_failure(task, results)
                if failure:
                    results[task_id] = self._skipped(task, failure)
                else:
                    runnable.append(task)
                pending.remove(task_id)
            executions = await asyncio.gather(*(limited(task) for task in runnable))
            results.update({item.task_id: item for item in executions})
        return ScheduleResult(tasks=results)

    async def _execute(self, task: SkillTask) -> TaskExecution:
        max_attempts = task.max_attempts
        if max_attempts is None:
            max_attempts = self.runtime.registry.load(task.skill_id).manifest.retry_policy.max_attempts
        last_result: SkillResult | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                last_result = await asyncio.wait_for(
                    self.runtime.execute(task.skill_id, task.inputs, task.context),
                    timeout=task.timeout_seconds,
                )
            except (asyncio.TimeoutError, TimeoutError):
                last_result = SkillResult(
                    skill_id=task.skill_id,
                    status=SkillStatus.FAILED,
                    issues=[ValidationIssue(validator="scheduler_timeout", message=f"超过 {task.timeout_seconds} 秒")],
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_result = SkillResult(
                    skill_id=task.skill_id,
                    status=SkillStatus.FAILED,
                    issues=[ValidationIssue(validator="scheduler_exception", message=str(exc))],
                )
            if last_result.status != SkillStatus.FAILED or attempt == max_attempts:
                return TaskExecution(task_id=task.task_id, attempts=attempt, result=last_result)
            if self.retry_delay_seconds:
                await asyncio.sleep(self.retry_delay_seconds * attempt)
        raise AssertionError("unreachable")

    @staticmethod
    def _validate_unique(tasks: list[SkillTask]) -> list[SkillTask]:
        ids = [task.task_id for task in tasks]
        if len(ids) != len(set(ids)):
            raise ScheduleError("task_id 不能重复")
        return tasks

    @staticmethod
    def _validate_graph(by_id: dict[str, SkillTask]) -> None:
        for task in by_id.values():
            missing = set(task.dependencies) - set(by_id)
            if missing:
                raise ScheduleError(f"任务 {task.task_id} 缺少依赖定义: {', '.join(sorted(missing))}")
            if task.task_id in task.dependencies:
                raise ScheduleError(f"任务 {task.task_id} 不能依赖自身")

    @staticmethod
    def _dependency_failure(task: SkillTask, results: dict[str, TaskExecution]) -> str | None:
        failed = [dep for dep in task.dependencies if results[dep].result.status != SkillStatus.PASSED]
        return f"依赖未通过: {', '.join(failed)}" if failed else None

    @staticmethod
    def _skipped(task: SkillTask, reason: str) -> TaskExecution:
        return TaskExecution(
            task_id=task.task_id,
            attempts=0,
            result=SkillResult(
                skill_id=task.skill_id,
                status=SkillStatus.SKIPPED,
                issues=[ValidationIssue(validator="scheduler_dependency", message=reason)],
            ),
        )
