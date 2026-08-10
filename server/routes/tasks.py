"""
任务执行路由 — 统一 SSE 流式等待接口

GET  /api/tasks/{project}/{group}/stream   读 request.json → 调模块 run() → SSE 推送进度
POST /api/tasks/{project}/{group}/cancel   设置取消信号（真取消，模块协作）

模块只需在 run() 里调 progress(stage, message, percent)；
支持取消的模块（C/D/E）run() 增加可选参数 cancel_event，在关键循环点
调 autolib.cancel.check_cancel() 抛出 TaskCancelled 中断执行。
"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import asyncio
import inspect
import json
import importlib
import threading
from queue import Queue as ThreadQueue, Empty

from server import TASKS_DIR, check_project
from autolib.cancel import TaskCancelled, check_cancel

router = APIRouter()

GROUP_MODULE = {
    "C": "modules.c_polish",
    "D": "modules.d_lang_check",
    "E": "modules.e_workflow",
}

# 活动任务的取消信号注册表：key = f"{project}/{group}" → threading.Event
_active_cancels: dict[str, threading.Event] = {}
_cancels_lock = threading.Lock()


def _cancel_key(project: str, group: str) -> str:
    return f"{project}/{group}"


@router.post("/{project}/{group}/cancel")
async def cancel_task(project: str, group: str):
    """设置取消信号：SSE 消费者收到 cancelled 事件，模块在下一检查点中断。"""
    if group not in GROUP_MODULE:
        raise HTTPException(400, f"无效组: {group}")
    check_project(project)
    with _cancels_lock:
        ev = _active_cancels.get(_cancel_key(project, group))
    if ev is None:
        # 没有活动任务也返回成功（幂等）
        return {"status": "cancelled", "message": "没有活动任务"}
    ev.set()
    return {"status": "cancelled", "message": "取消信号已发送"}


@router.get("/{project}/{group}/stream")
async def task_stream(project: str, group: str):
    """SSE 流式任务执行。"""
    if group not in GROUP_MODULE:
        raise HTTPException(400, f"无效组: {group}")
    check_project(project)

    req_path = TASKS_DIR / project / group / "request.json"
    if not req_path.exists():
        raise HTTPException(400, f"请先提交 {group} 组请求")

    mod = importlib.import_module(GROUP_MODULE[group])
    run_fn = getattr(mod, "run")

    tq: ThreadQueue = ThreadQueue()
    done = threading.Event()
    cancel_event = threading.Event()

    key = _cancel_key(project, group)
    with _cancels_lock:
        _active_cancels[key] = cancel_event

    def _in_thread():
        try:
            def _progress(stage, msg, pct):
                check_cancel(cancel_event)
                tq.put({"stage": stage, "message": msg, "percent": pct})

            # run() 支持 cancel_event 参数则传入（模块协作取消）
            kwargs = {"progress": _progress}
            if "cancel_event" in inspect.signature(run_fn).parameters:
                kwargs["cancel_event"] = cancel_event

            result = run_fn(str(TASKS_DIR / project), **kwargs)
            check_cancel(cancel_event)
            tq.put({"stage": "done", "message": "完成", "percent": 100, "result": result})
        except TaskCancelled:
            tq.put({"stage": "cancelled", "message": "任务已取消", "percent": 0})
        except Exception as exc:
            tq.put({"stage": "error", "message": str(exc), "percent": 0})
        finally:
            done.set()
            with _cancels_lock:
                _active_cancels.pop(key, None)

    threading.Thread(target=_in_thread, daemon=True).start()

    async def _event_stream():
        try:
            while True:
                try:
                    data = tq.get(timeout=0.2)
                except Empty:
                    if done.is_set():
                        break
                    await asyncio.sleep(0.1)
                    continue
                yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                if data["stage"] in ("done", "cancelled"):
                    # 模块内 _p("done") 只是进度信息（无 result），真正的 done
                    # 由本函数在 run_fn 返回后推送（带 result）。只有带 result
                    # 的 done 才结束流，否则继续消费队列。
                    # cancelled 事件总是结束流。
                    if data["stage"] == "cancelled" or "result" in data:
                        break
                    continue
                # error 事件后不 break：模块内 _p("error") 之后通常还会返回
                # 兜底结果并以 done 事件推送，前端需要它来渲染结果面板。
                # 异常分支（_in_thread except）只推 error 不推 done，循环会因
                # done.is_set() 在队列空时退出，不会死等。
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
