"""In-process B run coordinator with durable state and event history."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any

from modules.b_agent import run_async
from modules.b_agent.core import ArtifactStore, RunEvent, RunStatus, Stage
from server.services.b_provider_svc import build_server_provider, build_server_retriever



class RunAlreadyActive(RuntimeError):
    pass


class BRunCoordinator:
    def __init__(self):
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        # 检查点等待信号：asyncio.Event，供 run() 等待、checkpoint API 唤醒
        self._signals: dict[tuple[str, str], tuple[asyncio.Event, asyncio.AbstractEventLoop]] = {}
        self._lock = threading.Lock()

    def active(self, project: str, run_id: str) -> bool:
        with self._lock:
            task = self._tasks.get((project, run_id))
            return bool(task and not task.done())

    def start(self, project: str, project_dir: Path, run_id: str) -> asyncio.Task:
        key = (project, run_id)
        with self._lock:
            existing = self._tasks.get(key)
            if existing and not existing.done():
                raise RunAlreadyActive(f"运行 {run_id} 已在执行")
            task = asyncio.create_task(self._execute(project_dir, run_id, project), name=f"b:{project}:{run_id}")
            self._tasks[key] = task
            task.add_done_callback(lambda finished: self._complete(key, finished))
            return task

    def _create_signal(self, project: str, run_id: str) -> asyncio.Event:
        """创建 asyncio.Event，供 run() 等待检查点和 API 路由唤醒用。"""
        event = asyncio.Event()
        with self._lock:
            self._signals[(project, run_id)] = (event, asyncio.get_running_loop())
        return event

    def signal(self, project: str, run_id: str) -> bool:
        """唤醒在检查点等待的任务。返回 True 表示确实唤醒了。"""
        key = (project, run_id)
        with self._lock:
            entry = self._signals.get(key)
            if entry is None:
                return False
            event, loop = entry
            if event.is_set():
                return False
            loop.call_soon_threadsafe(event.set)
            return True

    def _complete(self, key, task: asyncio.Task) -> None:
        if task.cancelled():
            self._cleanup_signal(*key)
            self._discard(key)
            return
        exc = task.exception()
        if exc is not None:
            # 异常已在 _execute 内转为 FAILED 状态 + run_execution_error 事件，
            # 这里只记录日志，避免静默吞掉
            logging.getLogger("autoresearch.b_run").warning(
                "B run %s 执行失败: %s", key, exc,
            )
        self._cleanup_signal(*key)
        self._discard(key)

    def _cleanup_signal(self, project: str, run_id: str):
        with self._lock:
            self._signals.pop((project, run_id), None)

    def _discard(self, key):
        with self._lock:
            self._tasks.pop(key, None)

    async def _execute(self, project_dir: Path, run_id: str, project: str | None = None) -> dict[str, Any]:
        from server.services.compile_svc import compile_latex
        store = ArtifactStore(project_dir)

        # 创建检查点等待信号
        checkpoint_signal = self._create_signal(project or str(project_dir.name), run_id)

        def progress(stage: str, message: str, percent: int) -> None:
            try:
                state = store.load_state(run_id)
                store.append_event(RunEvent(
                    event_type="progress", run_id=run_id, stage=state.current_stage,
                    status=state.status, details={"stage_key": stage, "message": message, "percent": percent},
                ))
            except (OSError, ValueError):
                pass

        try:
            return await run_async(
                str(project_dir), run_id=run_id, provider=build_server_provider(),
                checkpoint_signal=checkpoint_signal,
                academic_retriever=build_server_retriever(project_dir),
                compile_fn=compile_latex, progress=progress,
            )
        except Exception as exc:
            try:
                state = store.load_state(run_id)
                if state.status in {RunStatus.READY, RunStatus.RETRY_PENDING, RunStatus.RUNNING, RunStatus.VALIDATING}:
                    state.status = RunStatus.FAILED
                    state.blocked_reason = str(exc)
                    store.save_state(state)
                store.append_event(RunEvent(
                    event_type="run_execution_error", run_id=run_id, stage=state.current_stage,
                    status=state.status, details={"message": str(exc)},
                ))
            finally:
                raise

    @staticmethod
    def read_events(project_dir: Path, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        path = ArtifactStore(project_dir).run_dir(run_id) / "events.jsonl"
        if not path.exists():
            return []
        events = []
        for event_id, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if event_id <= after or not line.strip():
                continue
            item = json.loads(line)
            item["event_id"] = event_id
            events.append(item)
        return events


b_run_coordinator = BRunCoordinator()
