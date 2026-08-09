"""任务取消协作机制（autolib 公共层，供 modules 与 server 复用）。

设计：
- 模块 run() 增加可选参数 ``cancel_event: threading.Event | None``；
- 模块在关键循环点调用 :func:`check_cancel`，已取消则抛 :class:`TaskCancelled`；
- 任务路由（server/routes/tasks.py）捕获 TaskCancelled → 推 cancelled 事件；
- 不传 cancel_event 时行为与旧版完全一致（向后兼容）。
"""

from threading import Event
from typing import Optional

__all__ = ["TaskCancelled", "check_cancel"]


class TaskCancelled(Exception):
    """模块检测到取消信号时抛出，由任务路由捕获转为 cancelled 事件。"""


def check_cancel(cancel_event: Optional[Event]) -> None:
    """检查取消信号；已取消则抛 TaskCancelled。"""
    if cancel_event is not None and cancel_event.is_set():
        raise TaskCancelled("任务已取消")
