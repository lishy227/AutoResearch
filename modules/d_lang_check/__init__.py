r"""
D 组 — 学术语言工具箱（DeepSeek 方向，2026-08 重构）

六大能力全部由 DeepSeek LLM 驱动（capabilities.py + llm_service.py + llm_prompts.py）:
  1. lang_check         语言检查（语法/拼写/时态/风格/逻辑）→ list[dict]
  2. academize          学术风格转换（口语 → 正式）→ str
  3. generate_title     5 个候选标题（方法/结论/疑问/简洁/描述）→ dict
  4. generate_abstract  B-M-R-C 结构化摘要 → dict
  5. paraphrase         5 维段落改写 → dict
  6. cite_check         引用完整性审计（3 阶段：CrossRef + LLM + 正则 + Semantic Scholar）→ list[dict]

入口与分流:
  run(paper_dir, progress) → 读 D/request.json，按 action / _meta.task / mode 字段分流

架构:
  __init__.py       ← 入口 + 分流 + 契约转换（LLM 输出 → 前端 DTO）
  capabilities.py   ← 6 个能力的纯 LLM 实现（唯一真实实现）
  llm_service.py    ← DeepSeek 客户端（重试/JSON 容错/配置）
  llm_prompts.py    ← 6 套学术提示词（融合 ARS 审稿规则）
  latex_protect.py  ← LaTeX 拆装保护（strip_latex/restore_latex + 过滤器）
  models.py         ← 数据模型 + 前端 DTO 转换
  mock_service.py   ← 离线/测试模式（固定示例数据）

配置:
  D_LANG_SERVICE=llm            默认：DeepSeek 驱动（推荐）
  D_LANG_SERVICE=mock           离线/测试：MockService 固定数据
  LLM_API_KEY / LLM_BASE_URL / LLM_MODEL   DeepSeek 连接配置（见 .env）

progress 回调签名: progress(stage: str, message: str, percent: int) -> None
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Callable, Optional

from autolib.cancel import check_cancel

from .capabilities import (
    check_language, academize_text, generate_titles,
    generate_abstract, paraphrase_text, check_citations,
    VALID_DISCIPLINES, VALID_STRENGTHS,
    VALID_TITLE_FOCUS, VALID_PARAPHRASE_STYLES, RISK_LEVELS,
)
from .models import (
    CheckResult, LanguageFeedbackResponse,
    suggestion_to_check_result, check_results_to_frontend,
    title_candidates_to_frontend, abstract_result_to_frontend,
    paraphrase_result_to_frontend,
)
from .latex_protect import LatexProtector

logger = logging.getLogger("autoresearch.d_lang_check")


# ═══════════════════════════════════════════════════════════════
# 模块元数据（交付清单 — 任务拆解 P29）
# ═══════════════════════════════════════════════════════════════

__module_meta__ = {
    "name": "D 组 — 学术语言工具箱（DeepSeek 方向）",
    "version": "0.7.0",
    "description": "6 大能力全部由 DeepSeek LLM 驱动：语言检查/学术转换/标题/摘要/改写/引用审计",
    "architecture": "run() 分流 → capabilities.py（唯一 LLM 实现）→ llm_service.py（DeepSeek 客户端）",
    "capabilities": [
        "lang_check", "academize", "generate_title",
        "generate_abstract", "paraphrase", "cite_check",
    ],
    "check_dimensions": ["grammar", "spelling", "tense", "style", "logic", "punctuation"],
    "title_focus_angles": sorted(VALID_TITLE_FOCUS),
    "supported_disciplines": sorted(VALID_DISCIPLINES),
    "dependencies": {
        "python_packages": ["httpx"],
        "external_api": "DeepSeek Chat Completions（OpenAI 兼容）",
        "api_keys": "LLM_API_KEY（.env）",
    },
    "offline_mode": "D_LANG_SERVICE=mock 时使用 MockService 固定数据（联调/测试用）",
    "output_impact": {
        "tex_sections": "生成标题/摘要/改写文本（不直接写 .tex 文件）",
        "citations": "cite_check 仅输出审计建议，不修改 refs.bib",
        "refs_bib": "否",
    },
    "new_latex_packages": [],
}


# ═══════════════════════════════════════════════════════════════
# 公开入口: run()
# ═══════════════════════════════════════════════════════════════

def run(
    paper_dir: str,
    progress: Optional[Callable] = None,
    cancel_event: Optional[object] = None,
) -> list[dict] | dict | str:
    """执行 D 组任务。按 request.json 中的 action/_meta.task 字段分流。

    任务类型:
      lang_check          → list[dict]  语言检查结果
      generate_title      → dict        候选标题 {"status":"ok","candidates":[...]}
      generate_abstract   → dict        B-M-R-C 摘要 {"status":"ok","abstract":{...}}

    任务从 D/request.json 读取。

    参数:
        paper_dir: 论文项目目录（tasks/{paper}/）
        progress:  可选进度回调 progress(stage, message, percent)
        cancel_event: 可选取消信号（threading.Event），已取消则抛 TaskCancelled
    """
    proj_dir = Path(paper_dir)

    def _p(stage: str, msg: str, pct: int) -> None:
        check_cancel(cancel_event)
        if progress:
            progress(stage, msg, pct)

    # ── 步骤 1: 读取请求 ──
    _p("init", "读取任务…", 5)

    req = _load_request(proj_dir)
    if req is None:
        _p("error", "未找到 D/request.json", 0)
        return [{
            "type": "style", "line": 1,
            "message": "未找到请求文件 (D/request.json)。请先在前端提交任务。",
            "fix": "",
        }]

    # ── 步骤 2: 判断任务类型 ──
    # 优先级: req.action > req._meta.task > 默认 lang_check
    action = req.get("action", "")
    if not action:
        action = req.get("_meta", {}).get("task", "")
    if not action or action in ("lang_check", "check"):
        # mode 字段后备: server 路径下 _meta.task 永远是 lang_check
        # 前端可在 request.json 中加 "mode": "title"|"abstract" 来触发生成功能
        mode = req.get("mode", "")
        if mode == "title":
            action = "generate_title"
        elif mode == "abstract":
            action = "generate_abstract"
        elif mode == "paraphrase":
            action = "paraphrase"
        elif mode == "cite_check":
            action = "cite_check"
        elif mode == "academize":
            action = "academize"
        else:
            action = "lang_check"

    logger.info("D 模块分流: action=%s project=%s",
                action, req.get("_meta", {}).get("project", "?"))

    # ── 分流执行 ──
    if action == "generate_title":
        return _run_generate_title(req, proj_dir, _p)
    elif action == "generate_abstract":
        return _run_generate_abstract(req, proj_dir, _p)
    elif action == "paraphrase":
        return _run_paraphrase(req, proj_dir, _p)
    elif action == "cite_check":
        return _run_cite_check(req, proj_dir, _p)
    elif action == "academize":
        return _run_academize(req, proj_dir, _p)
    elif action == "lang_check":
        return _run_lang_check(req, proj_dir, _p, cancel_event)
    else:
        _p("error", f"未知任务类型: {action}", 0)
        return [{
            "type": "style", "line": 1,
            "message": f"未知任务类型: '{action}'。支持: lang_check, generate_title, generate_abstract",
            "fix": "",
        }]


def _run_lang_check(
    req: dict,
    proj_dir: Path,
    _p: Callable,
    cancel_event: Optional[object] = None,
) -> list[dict]:
    """语言检查：D_LANG_SERVICE=mock 走 MockService（离线），默认走 DeepSeek。

    scope=full 时按文件分块逐块检查（行号映射回合并视图）；
    scope=selection 时单次检查选中文本。
    """
    scope = req.get("_meta", {}).get("scope", "selection")
    focus = req.get("focus", [])
    intent = req.get("intent", "")

    if scope == "full":
        return _run_lang_check_full(req, proj_dir, _p, focus, intent, cancel_event)

    text, context, focus, intent, scope = _parse_request(req, proj_dir)

    if not text or not text.strip():
        _p("done", "检查文本为空，跳过", 100)
        return []

    _p("init", f"检查范围: {scope} · {len(text)} 字符 · "
               f"维度: {', '.join(focus) if focus else '全部'}", 10)

    # ── 离线模式：MockService ──
    if os.environ.get("D_LANG_SERVICE", "llm").lower() == "mock":
        _p("checking", "离线模式：MockService…", 25)
        from .mock_service import MockService
        try:
            response = MockService().check_language(text, focus, context, intent)
        except Exception as e:
            _p("error", f"Mock 服务失败: {e}", 0)
            return [{"type": "style", "line": 1,
                     "message": f"Mock 服务失败: {e}", "fix": ""}]
        results = [
            suggestion_to_check_result(sug, text, source="mock")
            for sug in response.suggestions
        ]
        output = check_results_to_frontend(results)
        type_counts = _count_by_type(output)
        _p("done", "检查完成（Mock） — " + " · ".join(
            f"{t}: {c}" for t, c in sorted(type_counts.items())
        ) if type_counts else "检查完成（Mock）— 未发现问题", 100)
        return output

    # ── LLM 模式（默认）：DeepSeek ──
    _p("checking", "调用 DeepSeek 语言检查…", 25)
    try:
        output = check_language(text, focus=focus or None, intent=intent)
    except Exception as e:
        logger.error(f"语言检查失败: {e}")
        _p("error", f"检查失败: {e}", 0)
        return [{"type": "style", "line": 1,
                 "message": f"语言检查失败: {e}",
                 "fix": "请检查 .env 中 LLM_API_KEY 配置"}]

    # LaTeX 保护区过滤（LLM 偶发把 \\cite 等当问题报）
    _p("filtering", "过滤 LaTeX 保护区内的误报…", 80)
    try:
        protector = LatexProtector()
        results = [
            CheckResult(
                type=r.get("type", "style"),
                line=r.get("line", 1),
                message=r.get("message", ""),
                fix=r.get("fix", ""),
            )
            for r in output
        ]
        filtered = protector.filter(results)
        removed = len(results) - len(filtered)
        if removed > 0:
            _p("filtering", f"过滤了 {removed} 条 LaTeX 区内误报", 85)
        output = check_results_to_frontend(filtered)
    except Exception:
        pass

    type_counts = _count_by_type(output)
    summary = " · ".join(f"{t}: {c}" for t, c in sorted(type_counts.items()))
    _p("done",
       f"检查完成 — {summary}" if summary else "检查完成 — 未发现问题",
       100)
    return output


def _run_lang_check_full(
    req: dict,
    proj_dir: Path,
    _p: Callable,
    focus: list[str],
    intent: str,
    cancel_event: Optional[object] = None,
) -> list[dict]:
    """全文语言检查：按文件分块（merge_svc segments 坐标），逐块调 LLM。

    - 每块一个文件正文，块首行号 = 合并视图行号（前端编辑器坐标）
    - LLM 报块内行号 → 映射回合并视图行号
    - preamble（\\documentclass 等）不在任何 segment 内，天然不送检
    - DocGraph 骨架注入 prompt，让检查带结构上下文
    """
    chunks = _read_full_chunks(proj_dir)
    if not chunks:
        _p("error", "无可用文本（全文模式）", 0)
        return [{"type": "style", "line": 1,
                 "message": "无可用文本（全文模式）", "fix": ""}]

    outline_text = _build_outline_text(proj_dir)
    total = len(chunks)
    all_issues: list[dict] = []

    # 并发检查：语言检查是行/句级独立任务，块间零依赖，可并行。
    # 线程池 max_workers=3（DeepSeek 限流安全线），单块失败不中断整体。
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def _check_one(idx_chunk: tuple[int, dict]) -> dict:
        i, chunk = idx_chunk
        check_cancel(cancel_event)
        file = chunk.get("file", "")
        base = int(chunk.get("start_line", 1))
        chunk_intent = intent
        if outline_text:
            chunk_intent = (f"论文整体结构：\n{outline_text}\n"
                            f"当前检查文件：{file}"
                            + (f"\n用户要求：{intent}" if intent else ""))
        try:
            output = check_language(
                chunk["text"], focus=focus or None, intent=chunk_intent,
            )
        except Exception as e:
            logger.error(f"全文检查失败（{file}）: {e}")
            return {"error": True, "file": file, "base": base,
                    "message": str(e)}
        # 行号映射：块内行号 → 合并视图行号
        # （注：不再做 LaTeX 保护区过滤 —— check_language 内部已通过
        #  latex_to_text 剥离 LaTeX 命令（行号 1:1），LLM 接触不到 LaTeX，
        #  事后按原始文本行号过滤反而会误杀真实 issue（行号错位）。）
        for r in output:
            if r.get("line"):
                r["line"] = base + int(r["line"]) - 1
            if file:
                r["file"] = file
        return {"error": False, "file": file, "issues": output}

    max_workers = min(3, max(1, total))
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(_check_one, (i, chunk))
                   for i, chunk in enumerate(chunks, 1)]
        done_count = 0
        for fut in as_completed(futures):
            done_count += 1
            result = fut.result()
            if result["error"]:
                all_issues.append({
                    "type": "style", "line": result["base"],
                    "message": f"语言检查失败（{result['file']}）: {result['message']}",
                    "fix": "请检查 .env 中 LLM_API_KEY 配置",
                })
                _p("error",
                   f"检查失败（{result['file']}）: {result['message'][:80]}",
                   25 + int(done_count / total * 60))
            else:
                all_issues.extend(result["issues"])
                _p("checking",
                   f"检查完成 {done_count}/{total}：{result['file']}（"
                   f"{len(result['issues'])} 条）",
                   25 + int(done_count / total * 60))

    all_issues.sort(key=lambda r: r.get("line", 0))
    type_counts = _count_by_type(all_issues)
    summary = " · ".join(f"{t}: {c}" for t, c in sorted(type_counts.items()))
    _p("done",
       f"全文检查完成（{total} 个文件）— {summary}" if summary
       else f"全文检查完成（{total} 个文件）— 未发现问题",
       100)
    return all_issues


def _read_full_chunks(proj_dir: Path, max_chars: int = 3000) -> list[dict]:
    """全文模式按文件切块，坐标对齐合并视图。

    merge_svc.merge_project 返回 merged_text + segments（每文件字符偏移）。
    preamble 不在任何 segment 内（天然排除）；行号 = 偏移处换行数 + 1。
    单文件超过 max_chars 时再按行拆分（防御超长文件）。

    Returns:
        [{"text", "file", "start_line"}, ...]  start_line 为合并视图行号（1-based）
    """
    try:
        from server.services.merge_svc import merge_project
        merged = merge_project(proj_dir)
    except Exception as e:
        logger.warning(f"merge_project 失败，全文分块降级为空: {e}")
        return []

    merged_text = merged.get("merged_text", "")
    if not merged_text:
        return []

    chunks: list[dict] = []
    for seg in merged.get("segments", []):
        text = merged_text[seg["start"]:seg["end"]]
        if not text.strip():
            continue
        start_line = merged_text[: seg["start"]].count("\n") + 1
        file = seg.get("file", "")
        for sub in _split_chunk(text, start_line, max_chars):
            sub["file"] = file
            chunks.append(sub)
    return chunks


def _split_chunk(text: str, start_line: int, max_chars: int) -> list[dict]:
    """超长文本按行拆分为 ≤max_chars 的块，每块记录合并视图起始行号。"""
    if len(text) <= max_chars:
        return [{"text": text, "start_line": start_line}]
    lines = text.split("\n")
    out: list[dict] = []
    cur: list[str] = []
    cur_len = 0
    cur_start = start_line
    line_no = start_line
    for line in lines:
        if cur and cur_len + len(line) + 1 > max_chars:
            out.append({"text": "\n".join(cur), "start_line": cur_start})
            cur, cur_len = [], 0
            cur_start = line_no
        cur.append(line)
        cur_len += len(line) + 1
        line_no += 1
    if cur:
        out.append({"text": "\n".join(cur), "start_line": cur_start})
    return out


def _build_outline_text(proj_dir: Path) -> str:
    """DocGraph 论文骨架文本（节标题树），注入检查 prompt。失败返回空串。"""
    try:
        from autolib.latex_parser import LatexParser
        from autolib.doc_graph import DocGraph
        from autolib.utils import find_main_tex
        main = find_main_tex(proj_dir)
        if not main:
            return ""
        parser = LatexParser(str(proj_dir))
        paper = parser.parse_project(main)
        graph = DocGraph(paper, [str(proj_dir / "refs.bib")])
        lines: list[str] = []

        def _walk(nodes, indent=0):
            for n in nodes:
                lines.append("  " * indent + f"- {n.title} ({n.char_count} 字符)")
                _walk(n.children, indent + 1)

        _walk(graph.outline())
        return "\n".join(lines)
    except Exception as e:
        logger.debug(f"DocGraph outline 构建失败（跳过上下文）: {e}")
        return ""


def _run_academize(
    req: dict,
    proj_dir: Path,
    _p: Callable,
) -> str:
    """学术风格转换：DeepSeek 驱动。"""
    _p("init", "开始学术风格转换…", 5)

    text = _get_text_for_generation(req, proj_dir)
    if not text or not text.strip():
        _p("error", "无可用文本", 0)
        return ""

    discipline = req.get("discipline", "general")
    style_strength = req.get("style_strength", "moderate")

    _p("init", f"文本: {len(text)} 字符 · 学科: {discipline} · 强度: {style_strength}", 10)
    _p("transforming", "调用 DeepSeek 学术转换…", 30)

    try:
        result = academize_text(
            text, discipline=discipline, style_strength=style_strength,
        )
    except ValueError as e:
        _p("error", f"参数错误: {e}", 0)
        return {"status": "error", "message": str(e)}
    except Exception as e:
        logger.error(f"学术转换失败: {e}")
        _p("error", f"转换失败: {e}", 0)
        return {"status": "error", "message": str(e)}

    _p("done", f"转换完成 — {len(result)} 字符", 100)
    return result


def _run_generate_title(
    req: dict,
    proj_dir: Path,
    _p: Callable,
) -> dict:
    """执行标题生成: 5 个不同侧重点的候选标题。"""
    _p("init", "开始标题生成…", 5)

    text = _get_text_for_generation(req, proj_dir)
    if not text or not text.strip():
        _p("error", "无可用文本", 0)
        return {"status": "error", "message": "无可用文本。请提供论文内容。", "candidates": []}

    keywords = req.get("keywords", [])
    discipline = req.get("discipline", "general")
    intent = req.get("intent", "")
    focus = req.get("focus", "balanced")
    count = req.get("count", 5)

    _p("init", f"文本: {len(text)} 字符 · 关键词: {', '.join(keywords) if keywords else '自动提取'}", 10)

    _p("generating", "调用 DeepSeek 标题生成…", 30)
    try:
        titles = generate_titles(
            text, count=count, focus=focus,
            discipline=discipline, intent=intent,
        )
    except ValueError as e:
        _p("error", f"参数错误: {e}", 0)
        return {"status": "error", "message": str(e), "candidates": []}
    except Exception as e:
        logger.error(f"标题生成失败: {e}")
        _p("error", f"生成失败: {e}", 0)
        return {"status": "error", "message": str(e), "candidates": []}

    _p("generating", f"已生成 {len(titles)} 个候选", 80)

    output = title_candidates_to_frontend(titles)
    _p("done", f"标题生成完成 — {len(output)} 个候选", 100)
    return {"status": "ok", "candidates": output}


def _run_generate_abstract(
    req: dict,
    proj_dir: Path,
    _p: Callable,
) -> dict:
    """执行摘要生成: B-M-R-C 结构化摘要。"""
    _p("init", "开始摘要生成 (B-M-R-C 算法)…", 5)

    text = _get_text_for_generation(req, proj_dir)
    if not text or not text.strip():
        _p("error", "无可用文本", 0)
        return {"status": "error", "message": "无可用文本。请提供论文内容。", "abstract": None}

    discipline = req.get("discipline", "general")
    intent = req.get("intent", "")
    max_words = req.get("max_words", 250)

    _p("init", f"文本: {len(text)} 字符 · 目标: {max_words} 词", 10)

    _p("generating", "调用 DeepSeek 摘要生成 (B-M-R-C)…", 30)
    try:
        result_str, result_obj = generate_abstract(
            text, discipline=discipline, max_words=max_words,
            intent=intent, return_full=True,
        )
    except Exception as e:
        logger.error(f"摘要生成失败: {e}")
        _p("error", f"生成失败: {e}", 0)
        return {"status": "error", "message": str(e), "abstract": None}

    _p("generating", f"B-M-R-C 摘要完成 · {result_obj.word_count} 词", 80)

    output = abstract_result_to_frontend(result_obj)
    _p("done", f"摘要生成完成 — {result_obj.word_count} 词", 100)
    return {"status": "ok", "abstract": output}



def _run_cite_check(
    req: dict,
    proj_dir: Path,
    _p: Callable,
) -> list[dict]:
    """引用完整性审计（3 阶段：DOI CrossRef 验证 + DeepSeek 识别 + 正则过滤 + Semantic Scholar 推荐）。"""
    _p("init", "开始引用完整性审计（3 阶段）…", 5)

    text = _get_text_for_generation(req, proj_dir)
    if not text or not text.strip():
        _p("error", "无可用文本", 0)
        return [{"type": "cite_check", "line": 1,
                 "message": "无可用文本。请提供论文内容用于引用审计。",
                 "fix": ""}]

    discipline = req.get("discipline", "general")
    intent = req.get("intent", "")

    _p("init", f"文本: {len(text)} 字符 · 学科: {discipline}", 10)
    _p("checking", "Stage 1: CrossRef DOI 验证 + DeepSeek 论断识别…", 25)
    _p("filtering", "Stage 2: 正则过滤已带引用的句子…", 50)
    _p("recommending", "Stage 3: Semantic Scholar Top-5 推荐…", 75)

    try:
        issues, result = check_citations(
            text, discipline=discipline, intent=intent,
            return_full=True,
        )
    except Exception as e:
        logger.error(f"引用审计失败: {e}")
        _p("error", f"引用审计失败: {e}", 0)
        return [{"type": "cite_check", "line": 1,
                 "message": f"引用审计失败: {e}", "fix": ""}]

    _p("done", f"审计 {result.total_sentences} 句 · "
               f"{result.uncited_claims} 句缺引用 · "
               f"{result.cited_sentences} 句已有引用", 100)
    return issues


def _run_paraphrase(
    req: dict,
    proj_dir: Path,
    _p: Callable,
) -> dict:
    """段落改写（5 维度：句序/衔接/冗余/主题句/长句）。"""
    _p("init", "开始段落改写…", 5)

    text = _get_text_for_generation(req, proj_dir)
    if not text or not text.strip():
        _p("error", "无可用文本", 0)
        return {"status": "error", "message": "无可用文本。请提供段落内容。", "rewritten_text": ""}

    style = req.get("style", "academic")
    preserve_keywords = req.get("preserve_keywords", [])
    intent = req.get("intent", "")

    _p("init", f"文本: {len(text)} 字符 · 风格: {style}", 10)

    _p("rewriting", "调用 DeepSeek 段落改写…", 30)
    try:
        result_str, result_obj = paraphrase_text(
            text, style=style,
            preserve_keywords=preserve_keywords,
            intent=intent, return_full=True,
        )
    except ValueError as e:
        _p("error", f"参数错误: {e}", 0)
        return {"status": "error", "message": str(e), "rewritten_text": ""}
    except Exception as e:
        logger.error(f"段落改写失败: {e}")
        _p("error", f"改写失败: {e}", 0)
        return {"status": "error", "message": str(e), "rewritten_text": ""}

    _p("rewriting", f"完成 — {len(result_obj.changes)} 处变更 · {len(result_obj.triggered_dimensions)} 个维度", 80)

    output = paraphrase_result_to_frontend(result_obj)
    _p("done", f"改写完成 — {len(result_obj.triggered_dimensions)} 个维度触发", 100)
    return {"status": "ok", "paraphrase": output}

def _get_text_for_generation(req: dict, proj_dir: Path) -> str:
    """从 request.json 或项目目录获取生成所需的论文文本。"""
    # 优先: selection.text
    text = req.get("selection", {}).get("text", "")
    if text.strip():
        return text
    # 其次: full_text 字段
    text = req.get("full_text", "")
    if text.strip():
        return text
    # 最后: 从项目目录读取全文
    return _read_full_text(proj_dir)


# ═══════════════════════════════════════════════════════════════
# 内部: 请求加载 & 解析
# ═══════════════════════════════════════════════════════════════

def _load_request(proj_dir: Path) -> Optional[dict]:
    """加载 D/request.json。"""
    req_path = proj_dir / "D" / "request.json"
    if not req_path.exists():
        return None
    try:
        return json.loads(req_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, Exception) as e:
        logger.warning(f"request.json 解析失败: {e}")
        return None


def _parse_request(req: dict, proj_dir: Path) -> tuple[str, str, list[str], str, str]:
    """解析 request.json → (text, context, focus, intent, scope)。"""
    scope = req.get("_meta", {}).get("scope", "selection")

    text = ""
    if scope == "selection" and req.get("selection"):
        text = req["selection"].get("text", "")
    elif scope == "full":
        text = _read_full_text(proj_dir)

    context = req.get("context", "")
    focus = req.get("focus", [])
    intent = req.get("intent", "")

    return text, context, focus, intent, scope


def _read_full_text(proj_dir: Path) -> str:
    """全文模式: 读取并合并整个项目文本。"""
    # 尝试 merge_svc
    try:
        from server.services.merge_svc import merge_project
        merged = merge_project(proj_dir)
        text = merged.get("merged_text", "")
        if text:
            return text
    except Exception:
        pass

    # 降级: 读取 main.tex
    main_candidate = proj_dir / "main.tex"
    if main_candidate.exists():
        return main_candidate.read_text(encoding="utf-8", errors="replace")

    for tex_file in proj_dir.rglob("*.tex"):
        try:
            return tex_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
    return ""


def _count_by_type(results: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        t = r.get("type", "unknown")
        counts[t] = counts.get(t, 0) + 1
    return counts


# ═══════════════════════════════════════════════════════════════
# 自测
# ═══════════════════════════════════════════════════════════════

def _self_test():
    """快速自测: run() 全部分流（6 个能力），LLM 用假响应注入，不触网。

    用法: python -c "import sys; sys.path.insert(0, '.');
           from modules.d_lang_check import _self_test; _self_test()"
    """
    import tempfile, shutil
    from . import capabilities as _cap

    # ── 假 LLM：按 system prompt 特征返回对应 JSON ──
    def _fake_call_llm(system, user, **kw):
        if "语言质量检查" in system:
            return json.dumps({"issues": [{
                "type": "grammar", "line": 2,
                "original": "results shows",
                "message": "主谓不一致", "fix": "results show",
                "confidence": 0.9,
            }]}, ensure_ascii=False)
        if "学术风格转换" in system:
            return json.dumps({"academized_text": "We conducted extensive experiments.",
                               "changes": [{"original": "did a lot of tests",
                                            "replacement": "conducted extensive experiments",
                                            "rationale": "formal"}]}, ensure_ascii=False)
        if "标题" in system and "标题生成" in system:
            return json.dumps({"candidates": [
                {"title": "PRISM: Structured Memory for Long Documents",
                 "focus": "method", "rationale": "names the method"}]}, ensure_ascii=False)
        if "摘要" in system:
            return json.dumps({"background": "Long documents challenge LLMs.",
                               "methods": "We propose PRISM.",
                               "results": "23% ROUGE-L gain.",
                               "conclusion": "Enables 100k+ token processing.",
                               "full_abstract": "Long documents challenge LLMs. "
                                                 "We propose PRISM. 23% ROUGE-L gain. "
                                                 "Enables 100k+ token processing."},
                              ensure_ascii=False)
        if "改写" in system:
            return json.dumps({"rewritten_text": "The transformer architecture is widely used.",
                               "changes": [{"original": "a", "replacement": "b", "reason": "[coherence]"}],
                               "triggered_dimensions": ["coherence"]}, ensure_ascii=False)
        if "引用" in system:
            return json.dumps({"claims": [{
                "sentence": "Recent studies show transformers dominate NLP.",
                "line": 1, "reason": "具体研究结果需要引用",
                "risk_level": "medium", "confidence": 0.8,
                "suggested_action": "引用一篇 transformer 综述"}]},
                              ensure_ascii=False)
        raise AssertionError(f"未识别的 system prompt: {system[:60]}")

    _orig = _cap.call_llm
    _cap.call_llm = _fake_call_llm

    tmp = Path(tempfile.gettempdir()) / "_d_self_test"
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "D").mkdir(parents=True)

    sample = (
        "The transformer architecture has been widely used in NLP. "
        "The results shows that our method is good. "
        "We did a lot of tests to verify \\cite{vaswani2017}."
    )

    cases = [
        ("lang_check", list, lambda r: r and r[0]["fix"] == "results show"),
        ("academize", str, lambda r: "conducted" in r),
        ("generate_title", dict, lambda r: r["candidates"][0]["focus"] == "method"),
        ("generate_abstract", dict, lambda r: bool(r.get("abstract")) and r["abstract"]["word_count"] > 0),
        ("cite_check", list, lambda r: r and r[0]["risk_level"] == "medium"),
        ("paraphrase", dict, lambda r: r["paraphrase"]["triggered_dimensions"] == ["coherence"]),
    ]

    ok = True
    for action, typ, check in cases:
        req = {
            "_meta": {"task": action, "project": "_d_self_test",
                      "scope": "selection", "paper_dir": str(tmp)},
            "selection": {"text": sample, "file": "test.tex"},
            "discipline": "computer-science",
        }
        (tmp / "D" / "request.json").write_text(
            json.dumps(req, ensure_ascii=False), encoding="utf-8")
        result = run(str(tmp), progress=lambda s, m, pc: None)
        passed = isinstance(result, typ) and check(result)
        ok &= passed
        print(f"  [{'OK ' if passed else 'FAIL'}] {action} → {type(result).__name__}"
              f" {str(result)[:80]}")

    _cap.call_llm = _orig
    shutil.rmtree(tmp)
    print("自测:", "全部通过" if ok else "存在失败")
    return ok



if __name__ == "__main__":
    _self_test()