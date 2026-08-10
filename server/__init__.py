"""
server — AutoResearch 后端

公共常量:
    TASKS_DIR: 论文项目根目录
    check_project(name): 校验项目是否存在，404
"""

from pathlib import Path
from fastapi import HTTPException

TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"


def check_project(name: str) -> None:
    """验证项目是否存在，不存在则 404；同时拦截路径穿越（统一安全收口）。"""
    root = TASKS_DIR.resolve()
    if Path(name).is_absolute():
        raise HTTPException(400, f"项目名非法: {name}")
    target = (root / name).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise HTTPException(400, f"项目名非法: {name}")
    if target == root or not target.is_dir():
        raise HTTPException(404, f"项目 '{name}' 不存在")
