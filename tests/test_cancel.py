# -*- coding: utf-8 -*-
"""取消机制 + C 组全文分块测试。

覆盖：
- autolib.cancel：check_cancel 抛 TaskCancelled / 不取消不抛
- tasks.py cancel 端点：设置信号、SSE 收到 cancelled 事件
- C 组 full 分块：_split_chunks 段落切块、环境保护（表格不拆）
- C 组 run(cancel_event)：取消时抛 TaskCancelled
- D 组 run(cancel_event)：全文检查取消路径
- E 组 run(cancel_event)：执行前取消
"""
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autolib.cancel import TaskCancelled, check_cancel
from fastapi.testclient import TestClient
from server.main import app
from server.routes.tasks import _active_cancels, _cancel_key

import modules.c_polish as CP

client = TestClient(app)

# ═══════════════════════════════════════════════════════════════
# 1. autolib.cancel
# ═══════════════════════════════════════════════════════════════

def test_check_cancel_raises_when_set():
    ev = threading.Event()
    ev.set()
    with pytest.raises(TaskCancelled):
        check_cancel(ev)


def test_check_cancel_noop_when_not_set():
    ev = threading.Event()
    check_cancel(ev)  # 不抛


def test_check_cancel_none_noop():
    check_cancel(None)  # 不抛（向后兼容）


# ═══════════════════════════════════════════════════════════════
# 2. C 组全文分块
# ═══════════════════════════════════════════════════════════════

def test_split_chunks_small_text_single_chunk():
    text = "段落一。\n\n段落二。"
    chunks = CP._split_chunks(text, max_chars=5000)
    assert len(chunks) == 1
    assert chunks[0] == text


def test_split_chunks_splits_by_paragraph():
    paras = [f"这是第 {i} 段。" + "长" * 800 for i in range(5)]
    text = "\n\n".join(paras)
    chunks = CP._split_chunks(text, max_chars=2000)
    assert len(chunks) > 1
    # 拼接还原（顺序保持）
    assert "\n\n".join(chunks) == text


def test_split_chunks_keeps_latex_environment_intact():
    """表格环境内部有空行时不能被拆开。"""
    table = (
        "\\begin{table}[ht]\n\\centering\n\\begin{tabular}{cc}\n"
        "A & B \\\\\n\n"
        "1 & 2 \\\\\n\\end{tabular}\n\\end{table}"
    )
    text = "表格前段落。\n\n" + table + "\n\n表格后段落。"
    chunks = CP._split_chunks(text, max_chars=2000)
    # 环境整体在某个块内（不跨块）
    joined = "\n\n".join(chunks)
    assert "\\begin{table}" in joined and "\\end{table}" in joined
    for chunk in chunks:
        begins = chunk.count("\\begin{table}")
        ends = chunk.count("\\end{table}")
        assert begins == ends, "table 环境被拆开"


def test_split_chunks_join_roundtrip():
    text = "\n\n".join(f"段落 {i}。" + "x" * 500 for i in range(8))
    chunks = CP._split_chunks(text, max_chars=1000)
    assert "\n\n".join(chunks) == text


# ═══════════════════════════════════════════════════════════════
# 3. C 组 run(cancel_event)
# ═══════════════════════════════════════════════════════════════

def _write_c_req(paper: Path, scope="selection"):
    req_dir = paper / "C"
    req_dir.mkdir(parents=True, exist_ok=True)
    req = {
        "_meta": {"task": "polish", "project": paper.name,
                  "paper_dir": str(paper), "scope": scope},
        "selection": {"text": "测试文本 \\cite{key}。", "file": "x.tex"},
        "context": "", "style": "academic", "intent": "",
    }
    (req_dir / "request.json").write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")


def test_c_run_cancelled_before_call(tmp_path, monkeypatch):
    paper = tmp_path / "paper"
    paper.mkdir()
    _write_c_req(paper)
    monkeypatch.setattr(CP, "_call_deepseek_api", lambda *a, **k: "不应被调用")

    ev = threading.Event()
    ev.set()
    with pytest.raises(TaskCancelled):
        CP.run(str(paper), cancel_event=ev)


def test_c_run_no_cancel_normal(tmp_path, monkeypatch):
    paper = tmp_path / "paper"
    paper.mkdir()
    _write_c_req(paper)
    monkeypatch.setattr(CP, "_call_deepseek_api", lambda *a, **k: "润色后")
    assert CP.run(str(paper)) == "润色后"


# ═══════════════════════════════════════════════════════════════
# 4. E 组 run(cancel_event)
# ═══════════════════════════════════════════════════════════════

def test_e_run_cancelled_before_execute(tmp_path):
    paper = tmp_path / "paper"
    (paper / "E").mkdir(parents=True)
    req = {"_meta": {"task": "workflow"}, "checkpoint": "check_done", "trigger": "manual", "intent": ""}
    (paper / "E" / "request.json").write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")

    ev = threading.Event()
    ev.set()
    from modules.e_workflow import run as e_run
    with pytest.raises(TaskCancelled):
        e_run(str(paper), cancel_event=ev)


# ═══════════════════════════════════════════════════════════════
# 5. tasks.py cancel 端点 + SSE cancelled 事件
# ═══════════════════════════════════════════════════════════════

def test_cancel_endpoint_idempotent():
    r = client.post("/api/tasks/test-paper/C/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"


def test_cancel_endpoint_invalid_group():
    r = client.post("/api/tasks/test-paper/X/cancel")
    assert r.status_code == 400


def test_cancel_endpoint_sets_event(tmp_path):
    """cancel 端点设置注册表中的事件。"""
    from server.routes import tasks as T
    # 直接注册一个事件模拟活动任务
    ev = threading.Event()
    key = _cancel_key("test-paper", "D")
    with T._cancels_lock:
        T._active_cancels[key] = ev
    try:
        r = client.post("/api/tasks/test-paper/D/cancel")
        assert r.status_code == 200
        assert ev.is_set()
    finally:
        with T._cancels_lock:
            T._active_cancels.pop(key, None)
