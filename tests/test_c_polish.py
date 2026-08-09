# -*- coding: utf-8 -*-
"""C 组（c_polish）测试：DeepSeek 润色引擎。

重点覆盖：
- selection / full 两种 scope 的 run() 流程
- preamble 剥离（完整文档 → 纯正文）
- 环境变量惰性读取（LLM_API_KEY 优先，兼容 DEEPSEEK_API_KEY；模型默认 deepseek-chat）
- API 失败降级返回原文

LLM 全部 mock（monkeypatch _call_deepseek_api / requests.post），不触网、不花钱。
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import modules.c_polish as CP


# ═══════════════════════════════════════════════════════════════
# 1. 环境变量惰性读取（与 D 组 llm_service 约定一致）
# ═══════════════════════════════════════════════════════════════

def test_get_api_key_prefers_llm_api_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-llm")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    assert CP._get_api_key() == "sk-llm"


def test_get_api_key_falls_back_to_deepseek(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    assert CP._get_api_key() == "sk-deepseek"


def test_get_api_key_empty(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert CP._get_api_key() == ""


def test_get_model_default_is_deepseek_chat(monkeypatch):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    assert CP._get_model() == "deepseek-chat"


def test_get_model_reads_llm_model(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat-custom")
    assert CP._get_model() == "deepseek-chat-custom"


# ═══════════════════════════════════════════════════════════════
# 2. preamble 剥离
# ═══════════════════════════════════════════════════════════════

def test_strip_preamble_full_document():
    text = (
        "\\documentclass{article}\n"
        "\\usepackage{graphicx}\n"
        "\\title{My Paper}\n"
        "\\author{Alice}\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\section{Intro}\n"
        "This is the body.\n"
        "\\bibliographystyle{plain}\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n"
    )
    body = CP._strip_preamble_and_extract_body(text)
    assert "\\documentclass" not in body
    assert "\\maketitle" not in body
    assert "\\bibliography" not in body
    assert "This is the body." in body


def test_strip_preamble_plain_fragment_unchanged():
    frag = "\\section{Intro}\nSome text with \\cite{key}."
    assert CP._strip_preamble_and_extract_body(frag) == frag


def test_strip_preamble_no_document_env_safe_fallback():
    text = "\\documentclass{article}\nNo begin document here."
    assert CP._strip_preamble_and_extract_body(text) == text


# ═══════════════════════════════════════════════════════════════
# 3. _call_deepseek_api：payload 组装 + 错误路径
# ═══════════════════════════════════════════════════════════════

class _FakeResp:
    def __init__(self, data):
        self._data = data
    def raise_for_status(self):
        pass
    def json(self):
        return self._data


def test_call_api_payload_and_response(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResp({"choices": [{"message": {"content": "润色后文本"}}]})

    monkeypatch.setattr(CP.requests, "post", fake_post)

    out = CP._call_deepseek_api("原始文本", "system prompt")
    assert out == "润色后文本"
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["json"]["model"] == "deepseek-chat"
    assert captured["json"]["max_tokens"] == 8192
    assert captured["json"]["temperature"] == 0.5


def test_call_api_missing_key_raises(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        CP._call_deepseek_api("text", "prompt")


# ═══════════════════════════════════════════════════════════════
# 4. run() 全流程（mock API）
# ═══════════════════════════════════════════════════════════════

def _write_request(paper: Path, scope: str = "selection", selection=None):
    req_dir = paper / "C"
    req_dir.mkdir(parents=True, exist_ok=True)
    req = {
        "_meta": {"task": "polish", "project": paper.name,
                  "paper_dir": str(paper), "scope": scope},
        "selection": selection,
        "context": "## 论文结构\n- 引言 [id=sec:intro]",
        "style": "academic",
        "intent": "保持术语统一",
    }
    (req_dir / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8")


def test_run_selection_mode(tmp_path, monkeypatch):
    paper = tmp_path / "paper"
    paper.mkdir()
    _write_request(paper, scope="selection",
                   selection={"text": "这是一个需要润色的段落 \\cite{key}。",
                              "file": "sections/intro.tex"})
    monkeypatch.setattr(CP, "_call_deepseek_api", lambda *a, **k: "润色后的段落。")

    progress_log = []
    out = CP.run(str(paper), progress=lambda s, m, p: progress_log.append((s, m)))

    assert out == "润色后的段落。"
    assert any(s == "done" for s, _ in progress_log)


def test_run_full_mode_merges_inputs(tmp_path, monkeypatch):
    paper = tmp_path / "paper"
    sections = paper / "sections"
    sections.mkdir(parents=True)
    (paper / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n"
        "\\input{sections/intro.tex}\n"
        "\\input{sections/method.tex}\n"
        "\\end{document}\n", encoding="utf-8")
    (sections / "intro.tex").write_text("\\section{Intro}\nIntroduction body.\n",
                                        encoding="utf-8")
    (sections / "method.tex").write_text("\\section{Method}\nMethod body.\n",
                                         encoding="utf-8")
    _write_request(paper, scope="full")

    captured = {}

    def _fake_polish(text, prompt, **k):
        captured["text"] = text
        return "ok"

    monkeypatch.setattr(CP, "_call_deepseek_api", _fake_polish)

    out = CP.run(str(paper))
    assert out == "ok"
    # 全文拼接：两个 \input 都被展开，preamble 元数据被剥离
    assert "Introduction body." in captured["text"]
    assert "Method body." in captured["text"]
    assert "\\documentclass" not in captured["text"]
    assert "\\input{" not in captured["text"]


def test_run_api_failure_degrades_to_original(tmp_path, monkeypatch):
    paper = tmp_path / "paper"
    paper.mkdir()
    _write_request(paper, scope="selection",
                   selection={"text": "原文内容。", "file": "x.tex"})

    def boom(text, prompt, **k):
        raise RuntimeError("API 挂了")

    monkeypatch.setattr(CP, "_call_deepseek_api", boom)
    assert CP.run(str(paper)) == "原文内容。"


def test_run_missing_request_raises(tmp_path):
    paper = tmp_path / "paper"
    paper.mkdir()
    with pytest.raises(ValueError, match="request.json"):
        CP.run(str(paper))


def test_run_selection_missing_text_raises(tmp_path):
    paper = tmp_path / "paper"
    paper.mkdir()
    _write_request(paper, scope="selection", selection=None)
    with pytest.raises(ValueError, match="selection.text"):
        CP.run(str(paper))
