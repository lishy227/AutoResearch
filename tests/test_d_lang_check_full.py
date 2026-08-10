# -*- coding: utf-8 -*-
"""D 组全文检查新增测试：分块、行号映射、语言自动识别、截断恢复。

LLM 全部假响应注入（monkeypatch capabilities.call_llm），不触网。
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.d_lang_check import run
from modules.d_lang_check import capabilities as CAP
from modules.d_lang_check import llm_service as LS


# ═══════════════════════════════════════════════════════════════
# 1. parse_json_response: 截断恢复（全文检查超 max_tokens 场景）
# ═══════════════════════════════════════════════════════════════

def test_parse_truncated_object_recovers_complete_items():
    """对象根 + 数组内多项，截断在第二项中间 → 恢复出第一项。"""
    raw = ('{"issues": [{"type": "style", "line": 1, "original": "\\\\doc", '
           '"message": "中文说明", "fix": "建议", "confidence": 0.3}, '
           '{"type": "grammar", "line": 3, "original": "x shows", "message": "未完成')
    data = LS.parse_json_response(raw)
    assert data == {"issues": [{"type": "style", "line": 1, "original": "\\doc",
                                "message": "中文说明", "fix": "建议", "confidence": 0.3}]}


def test_parse_truncated_array_recovers_complete_items():
    raw = '[{"a": 1}, {"b": 2'
    assert LS.parse_json_response(raw) == [{"a": 1}]


def test_parse_truncated_single_item_raises():
    """截断在唯一项中间 → 无法恢复，抛 ValueError（调用方兜底展示错误）。"""
    with pytest.raises(ValueError):
        LS.parse_json_response('{"issues": [{"type": "grammar", "message": "未完')


def test_parse_still_handles_mixed_text():
    """截断恢复取代旧 bracket-extraction 后，前缀文本 + 完整 JSON 仍可解析。"""
    assert LS.parse_json_response('prefix text {"a": 1} suffix') == {"a": 1}


# ═══════════════════════════════════════════════════════════════
# 2. detect_text_language: 语言自动识别
# ═══════════════════════════════════════════════════════════════

def test_detect_zh():
    assert CAP.detect_text_language("这是中文论文，包含 CNN 和 Transformer 术语。") == "zh"
    assert CAP.detect_text_language("精度达 92.3%，对比基线提升明显。") == "zh"


def test_detect_en():
    assert CAP.detect_text_language("The transformer achieves state of the art.") == "en"
    assert CAP.detect_text_language("") == "en"


def test_detect_mixed_zh_majority():
    """中英混排但中文为主 → zh。"""
    assert CAP.detect_text_language("我们使用 CNN 模型进行图像分类实验，效果显著。") == "zh"


# ═══════════════════════════════════════════════════════════════
# 3. 全文分块检查：文件粒度 + 行号映射 + 中文提示词 + preamble 排除
# ═══════════════════════════════════════════════════════════════

MAIN_TEX = r"""\documentclass[conference]{IEEEtran}
\usepackage{graphicx}
\begin{document}
\input{sections/intro}
\input{sections/method}
\end{document}
"""

INTRO_TEX = """\\section{引言}
这是中文测试文本，存在语病。
第二行内容。
第三行内容。
"""

METHOD_TEX = """\\section{方法}
我们提出一种新方法。
"""


def _make_project(tmp_path):
    (tmp_path / "sections").mkdir()
    (tmp_path / "D").mkdir()
    (tmp_path / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    (tmp_path / "sections" / "intro.tex").write_text(INTRO_TEX, encoding="utf-8")
    (tmp_path / "sections" / "method.tex").write_text(METHOD_TEX, encoding="utf-8")
    return tmp_path


def _write_full_req(proj):
    req = {"_meta": {"task": "lang_check", "project": proj.name,
                     "paper_dir": str(proj), "scope": "full"},
           "focus": ["grammar", "spelling"], "intent": ""}
    (proj / "D" / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8")


def test_full_check_chunks_and_maps_lines(monkeypatch, tmp_path):
    """全文检查：按文件分块、行号映射到合并视图、preamble 不送检。"""
    proj = _make_project(tmp_path)
    _write_full_req(proj)

    seen_users = []

    def _fake(system, user, **kw):
        seen_users.append(user)
        # preamble 绝不送检
        assert "\\documentclass" not in user
        # 中文项目 → 中文提示词
        assert "中文期刊" in system
        # 块内行号（LLM 视角）
        return json.dumps({"issues": [{"type": "grammar", "line": 2,
                                       "original": "存在语病",
                                       "message": "语病", "fix": "修正",
                                       "confidence": 0.8}]}, ensure_ascii=False)

    monkeypatch.setattr(CAP, "call_llm", _fake)
    out = run(str(proj))

    assert isinstance(out, list) and len(out) == 2, f"期望 2 个文件的 issues，实际 {out}"
    # 每个文件各一条（fake 每条返回一个 issue）
    files = sorted(r.get("file", "") for r in out)
    assert files == ["sections/intro.tex", "sections/method.tex"]
    # 行号已映射为合并视图行号（> 各自块起始行），且按行号排序
    lines = [r["line"] for r in out]
    assert lines == sorted(lines)
    assert all(l >= 1 for l in lines)


def test_full_check_line_mapping_exact(monkeypatch, tmp_path):
    """精确验证：LLM 报块内行号 r → 合并视图行号 = 块起始行 + r - 1。"""
    proj = _make_project(tmp_path)
    _write_full_req(proj)

    def _fake(system, user, **kw):
        return json.dumps({"issues": [{"type": "style", "line": 1,
                                       "original": "x", "message": "m",
                                       "fix": "f", "confidence": 0.5}]},
                          ensure_ascii=False)

    monkeypatch.setattr(CAP, "call_llm", _fake)

    # 先算每个 segment 的合并视图起始行号
    from server.services.merge_svc import merge_project
    merged = merge_project(proj)
    mt = merged["merged_text"]
    expected = {}
    for seg in merged["segments"]:
        start_line = mt[: seg["start"]].count("\n") + 1
        expected[seg["file"]] = start_line

    out = run(str(proj))
    for r in out:
        assert r["line"] == expected[r["file"]], \
            f"{r['file']}: LLM 报第 1 行 → 合并视图 {r['line']}，期望 {expected[r['file']]}"


def test_full_check_docgraph_context_injected(monkeypatch, tmp_path):
    """DocGraph 骨架上下文注入 prompt（节标题出现在 user 消息里）。"""
    proj = _make_project(tmp_path)
    _write_full_req(proj)

    seen = []

    def _fake(system, user, **kw):
        seen.append(user)
        return '{"issues": []}'

    monkeypatch.setattr(CAP, "call_llm", _fake)
    run(str(proj))

    assert seen, "应至少调用一次 LLM"
    assert any("论文整体结构" in u and "引言" in u for u in seen), \
        "prompt 应包含 DocGraph 骨架（节标题）"


def test_full_check_english_prompt(monkeypatch, tmp_path):
    """英文项目 → 英文提示词（含 '语言质量检查' 英文版 system）。"""
    proj = tmp_path
    (proj / "sections").mkdir()
    (proj / "D").mkdir()
    (proj / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n"
        "\\input{sections/intro}\n\\end{document}\n", encoding="utf-8")
    (proj / "sections" / "intro.tex").write_text(
        "\\section{Intro}\nThe results shows that the model is good.\n",
        encoding="utf-8")
    _write_full_req(proj)

    def _fake(system, user, **kw):
        assert "中文期刊" not in system
        assert "语言质量检查" in system  # 英文版也含该字样（共享风格）
        return '{"issues": []}'

    monkeypatch.setattr(CAP, "call_llm", _fake)
    out = run(str(proj))
    assert isinstance(out, list)
