# -*- coding: utf-8 -*-
"""D 组（d_lang_check）测试：DeepSeek 重构后的 6 大能力 + 契约。

LLM 全部用假响应注入（monkeypatch capabilities.call_llm），不触网、不花钱。
"""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.d_lang_check import run
from modules.d_lang_check import capabilities as CAP
from modules.d_lang_check.latex_protect import strip_latex, restore_latex
from modules.d_lang_check import llm_service as LS


# ═══════════════════════════════════════════════════════════════
# 1. latex_protect: strip/restore 往返
# ═══════════════════════════════════════════════════════════════

ROUNDTRIP_CASES = [
    ("纯文本", "The model achieves 92% accuracy."),
    ("cite", r"The method of \cite{smith2024} achieves SOTA."),
    ("嵌套", r"We use \textbf{\textit{deep}} learning in \ref{fig:arch}."),
    ("数学", r"Loss is $L = \sum_i y_i$ and \[ E = mc^2 \]."),
    ("注释", "Accuracy is high. % comment here\nNext sentence."),
    ("verb", r"The command \verb|\section{x}| is literal."),
    ("环境", r"\begin{equation} a+b=c \end{equation} text."),
    ("中文", "精度达 \\textbf{92.3\\%}，对比 \\cite{li2023} 提升明显。"),
]


@pytest.mark.parametrize("name,text", ROUNDTRIP_CASES)
def test_strip_restore_roundtrip(name, text):
    protected, lmap = strip_latex(text)
    assert restore_latex(protected, lmap) == text


def test_strip_nested_outer_wins():
    p, m = strip_latex(r"A \textbf{B \cite{x} C} D")
    assert len(m) == 1  # 嵌套整体一个 token
    assert restore_latex(p, m) == r"A \textbf{B \cite{x} C} D"


def test_strip_empty_map_when_no_latex():
    p, m = strip_latex("plain text without commands")
    assert m == {}


# ═══════════════════════════════════════════════════════════════
# 2. capabilities: 空输入 + 参数校验（不触 LLM）
# ═══════════════════════════════════════════════════════════════

def test_empty_inputs_no_llm():
    assert CAP.check_language("") == []
    assert CAP.generate_titles("") == []
    assert CAP.academize_text("", return_full=True)[0] == ""
    assert CAP.generate_abstract("") == ""
    assert CAP.paraphrase_text("", return_full=True)[0] == ""
    assert CAP.check_citations("") == []


@pytest.mark.parametrize("fn,kwargs", [
    (CAP.academize_text, {"discipline": "bad"}),
    (CAP.academize_text, {"style_strength": "bad"}),
    (CAP.generate_titles, {"focus": "bad"}),
    (CAP.paraphrase_text, {"style": "bad"}),
    (CAP.check_citations, {"discipline": "bad"}),
])
def test_invalid_params_raise(fn, kwargs):
    with pytest.raises(ValueError):
        fn("some text", **kwargs)


def test_citation_marker_regex():
    assert CAP._has_citation_marker("shown in [1]")
    assert CAP._has_citation_marker(r"see \cite{abc}")
    assert CAP._has_citation_marker("(Smith, 2024)")
    assert not CAP._has_citation_marker("deep learning uses neural networks")


# ═══════════════════════════════════════════════════════════════
# 3. run() 全部分流（假 LLM 注入）
# ═══════════════════════════════════════════════════════════════

FAKE_RESPONSES = {
    "语言质量检查": {"issues": [{"type": "grammar", "line": 2, "original": "results shows",
                                 "message": "主谓不一致", "fix": "results show", "confidence": 0.9}]},
    "学术风格转换": {"academized_text": "We conducted extensive experiments.",
                     "changes": [{"original": "did a lot", "replacement": "conducted",
                                  "rationale": "formal"}]},
    "标题生成": {"candidates": [{"title": "PRISM: Structured Memory",
                                 "focus": "method", "rationale": "names the method"}]},
    "摘要": {"background": "B", "methods": "M", "results": "R", "conclusion": "C",
             "full_abstract": "B M R C"},
    "改写": {"rewritten_text": "Rewritten.",
             "changes": [{"original": "a", "replacement": "b", "reason": "[coherence]"}],
             "triggered_dimensions": ["coherence"]},
    "引用": {"claims": [{"sentence": "Recent studies show X.", "line": 1,
                          "reason": "需要引用", "risk_level": "medium",
                          "confidence": 0.8, "suggested_action": "引用综述"}]},
}


@pytest.fixture
def fake_llm(monkeypatch):
    def _fake(system, user, **kw):
        for key, payload in FAKE_RESPONSES.items():
            if key in system:
                return json.dumps(payload, ensure_ascii=False)
        raise AssertionError(f"未识别的 system prompt: {system[:60]}")
    monkeypatch.setattr(CAP, "call_llm", _fake)


@pytest.fixture
def project(tmp_path):
    """构造最小论文项目（含 D/request.json 写入辅助）。"""
    (tmp_path / "D").mkdir()
    return tmp_path


def _write_req(proj, task, **extra):
    req = {"_meta": {"task": task, "project": proj.name, "scope": "selection",
                     "paper_dir": str(proj)},
           "selection": {"text": "The results shows that the model is good. "
                                 "We did a lot of tests for \\cite{vaswani2017}.",
                         "file": "test.tex"},
           **extra}
    (proj / "D" / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8")


def test_run_lang_check(fake_llm, project):
    _write_req(project, "lang_check", focus=["grammar"])
    out = run(str(project))
    assert isinstance(out, list) and out
    assert out[0]["fix"] == "results show"
    assert set(out[0]) >= {"type", "line", "message", "fix"}


def test_run_academize(fake_llm, project):
    _write_req(project, "academize", discipline="computer-science", style_strength="moderate")
    out = run(str(project))
    assert isinstance(out, str) and "conducted" in out


def test_run_generate_title(fake_llm, project):
    _write_req(project, "generate_title", discipline="computer-science")
    out = run(str(project))
    assert out["status"] == "ok"
    assert out["candidates"][0]["focus"] == "method"
    assert set(out["candidates"][0]) >= {"text", "focus", "rationale"}


def test_run_generate_abstract(fake_llm, project):
    _write_req(project, "generate_abstract", discipline="computer-science", max_words=100)
    out = run(str(project))
    assert out["status"] == "ok"
    assert out["abstract"]["word_count"] > 0
    assert set(out["abstract"]) >= {"abstract", "background", "methods", "results",
                                    "conclusion", "word_count"}


def test_run_cite_check(fake_llm, project):
    _write_req(project, "cite_check", discipline="computer-science")
    out = run(str(project))
    assert isinstance(out, list) and out
    assert out[0]["risk_level"] == "medium"
    assert set(out[0]) >= {"sentence", "line", "reason", "risk_level",
                           "confidence", "suggested_action"}


def test_run_paraphrase(fake_llm, project):
    _write_req(project, "paraphrase", style="academic")
    out = run(str(project))
    assert out["status"] == "ok"
    assert out["paraphrase"]["triggered_dimensions"] == ["coherence"]


def test_run_mode_field_dispatch(fake_llm, project):
    """前端 'mode' 字段后备分流：mode=title → generate_title。"""
    _write_req(project, "lang_check", mode="title")
    out = run(str(project))
    assert out["status"] == "ok" and out["candidates"]


def test_run_mock_mode(monkeypatch, project):
    """D_LANG_SERVICE=mock：离线固定数据。"""
    monkeypatch.setenv("D_LANG_SERVICE", "mock")
    _write_req(project, "lang_check")
    out = run(str(project))
    assert isinstance(out, list)
    # Mock 数据每条都有前端四件套
    for item in out:
        assert set(item) >= {"type", "line", "message", "fix"}


def test_run_error_path(monkeypatch, project):
    """LLM 抛错 → 返回错误 dict，不裸崩。"""
    def _boom(system, user, **kw):
        raise LS.LLMServiceError("boom", code="API_ERROR", status=502)
    monkeypatch.setattr(CAP, "call_llm", _boom)
    _write_req(project, "lang_check")
    out = run(str(project))
    assert isinstance(out, list) and out[0]["message"]


# ═══════════════════════════════════════════════════════════════
# 4. llm_service: JSON 容错解析 + 配置
# ═══════════════════════════════════════════════════════════════

@pytest.mark.parametrize("raw,expected", [
    ('```json\n{"a": 1}\n```', {"a": 1}),           # markdown fence
    ('{"a": 1,}', {"a": 1}),                         # trailing comma
    ('prefix text {"a": 1} suffix', {"a": 1}),       # mixed text
    ('[1, 2, 3,]', [1, 2, 3]),                       # array trailing comma
])
def test_parse_json_response(raw, expected):
    assert LS.parse_json_response(raw) == expected


def test_parse_json_response_invalid():
    with pytest.raises(ValueError):
        LS.parse_json_response("not json at all")


def test_llm_config_env(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    assert LS._get_api_key() == "sk-test"
    assert LS._get_base_url() == "https://api.deepseek.com"
    assert LS._get_model() == "deepseek-chat"


def test_llm_config_fallback(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-fallback")
    assert LS._get_api_key() == "sk-fallback"
    assert LS._get_base_url() == "https://api.deepseek.com"
    assert LS._get_model() == "deepseek-chat"


def test_call_llm_no_key(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(LS.LLMServiceError) as ei:
        LS.call_llm("sys", "user")
    assert ei.value.code == "NO_API_KEY"


# ═══════════════════════════════════════════════════════════════
# 5. json_mode 兑底：DeepSeek 要求 prompt 含 'json' 字样
# ═══════════════════════════════════════════════════════════════

def test_json_mode_appends_json_instruction(monkeypatch):
    """json_mode=True 且提示词不含 'json' 时，自动追加 JSON 指令（DeepSeek 400 坑的兑底）。"""
    captured = {}

    def _fake_call(messages, model, temperature, max_tokens, json_mode, timeout):
        captured["messages"] = messages
        return '{"ok": true}'

    monkeypatch.setattr(LS, "_call_deepseek", _fake_call)
    monkeypatch.setenv("LLM_API_KEY", "sk-test")

    LS.call_llm("输出格式：{\"a\": 1}", "text", json_mode=True)
    msgs = captured["messages"]
    assert len(msgs) == 3
    assert "json" in msgs[-1]["content"].lower()


def test_json_mode_no_extra_message_when_prompt_has_json(monkeypatch):
    captured = {}

    def _fake_call(messages, model, temperature, max_tokens, json_mode, timeout):
        captured["messages"] = messages
        return '{"ok": true}'

    monkeypatch.setattr(LS, "_call_deepseek", _fake_call)
    monkeypatch.setenv("LLM_API_KEY", "sk-test")

    LS.call_llm("Output JSON format: {\"a\": 1}", "text", json_mode=True)
    assert len(captured["messages"]) == 2  # 不追加

