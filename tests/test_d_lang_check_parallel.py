# -*- coding: utf-8 -*-
"""并发检查测试：单块失败容错 + 结果排序。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.d_lang_check import run
from modules.d_lang_check import capabilities as CAP


def _make_project(tmp_path, n_files=3):
    """构造 n 个 sections 文件的项目（scope=full）。"""
    (tmp_path / "sections").mkdir()
    (tmp_path / "D").mkdir()
    inputs = "".join(f"\\input{{sections/sec{i}}}\n" for i in range(1, n_files + 1))
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n" + inputs + "\\end{document}\n",
        encoding="utf-8")
    for i in range(1, n_files + 1):
        (tmp_path / "sections" / f"sec{i}.tex").write_text(
            f"\\section{{第{i}节}}\n这是第{i}节的中文测试文本。\n", encoding="utf-8")
    req = {"_meta": {"task": "lang_check", "project": tmp_path.name,
                     "paper_dir": str(tmp_path), "scope": "full"},
           "focus": ["grammar"], "intent": ""}
    (tmp_path / "D" / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_parallel_single_chunk_failure_tolerated(monkeypatch, tmp_path):
    """某块 LLM 失败 → 不中断整体：错误条目 + 其余块结果都返回。"""
    proj = _make_project(tmp_path, n_files=3)

    def _fake(system, user, **kw):
        if "当前检查文件：sections/sec2.tex" in user:
            raise CAP.LLMServiceError("boom", code="API_ERROR", status=502)
        return json.dumps({"issues": [{"type": "grammar", "line": 1,
                                       "original": "x", "message": "m",
                                       "fix": "f", "confidence": 0.5}]},
                          ensure_ascii=False)

    monkeypatch.setattr(CAP, "call_llm", _fake)
    out = run(str(proj))

    assert isinstance(out, list)
    # 3 块：2 块成功各 1 条 + 1 条失败错误条目 = 3 条
    assert len(out) == 3, f"期望 3 条（2 成功 + 1 错误），实际 {len(out)}"
    errors = [r for r in out if "检查失败" in r.get("message", "")]
    ok = [r for r in out if "检查失败" not in r.get("message", "")]
    assert len(errors) == 1 and "sec2.tex" in errors[0]["message"]
    assert len(ok) == 2
    files = sorted(r.get("file", "") for r in ok)
    assert files == ["sections/sec1.tex", "sections/sec3.tex"]


def test_parallel_results_sorted_by_line(monkeypatch, tmp_path):
    """并发到达顺序随机，但最终结果按行号排序。"""
    proj = _make_project(tmp_path, n_files=3)

    def _fake(system, user, **kw):
        # 每块返回 2 条：行号故意乱序（3, 1）
        return json.dumps({"issues": [
            {"type": "grammar", "line": 3, "original": "x", "message": "m3",
             "fix": "f", "confidence": 0.5},
            {"type": "grammar", "line": 1, "original": "x", "message": "m1",
             "fix": "f", "confidence": 0.5},
        ]}, ensure_ascii=False)

    monkeypatch.setattr(CAP, "call_llm", _fake)
    out = run(str(proj))

    lines = [r["line"] for r in out]
    assert lines == sorted(lines), f"应按行号排序: {lines}"
    # 块起始行号不同（main body 之后 sec1/sec2/sec3 依次排列）
    assert len(set(r["file"] for r in out)) == 3
