r"""
C 组 — 学术润色引擎（调用 DeepSeek API）

### 功能说明
- 从 `tasks/{project}/C/request.json` 读取任务参数
- 支持段落润色（scope=selection）和全文润色（scope=full）
- 智能剥离 LaTeX Preamble（\documentclass、\usepackage、\title、\author 等）
- 调用 DeepSeek API 润色正文，保留所有 LaTeX 命令（\cite、\ref、\label）
- 本模块为纯函数式生成，不执行任何文件写入操作，确保原文安全
- 预览/确认/落盘由上层路由（/api/edit/apply）和前端确认栏负责

### 外部依赖
- API: DeepSeek (需配置环境变量 LLM_API_KEY，兼容 DEEPSEEK_API_KEY)
- Python 包: requests

### 产出影响
- 返回润色后的文本字符串（不修改任何 .tex 文件）
"""

import os
import json
import re
import requests
from pathlib import Path
from typing import Optional, Callable

from autolib.cancel import check_cancel


# ============ 环境变量配置（惰性读取，与 D 组 llm_service 约定一致） ============

def _get_api_key() -> str:
    """读取 API key：优先项目统一 LLM_API_KEY，兼容 DEEPSEEK_API_KEY。"""
    return os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY", "")


def _get_base_url() -> str:
    """读取 API base：优先 LLM_BASE_URL，默认 DeepSeek 官方地址。"""
    return (os.environ.get("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")


def _get_model() -> str:
    """读取模型名：优先 LLM_MODEL，默认 deepseek-chat（.env 已配置 LLM_MODEL）。"""
    return os.environ.get("LLM_MODEL") or "deepseek-chat"


# ============ 润色风格提示词模板 ============
STYLE_PROMPTS = {
    "academic": """
你是一位资深学术论文编辑，请对以下文本进行学术风格润色，要求：
1. 保持原文的核心观点、论证逻辑和所有 LaTeX 命令（\\cite、\\ref、\\label 等）不变
2. 使用正式、精确的学术语言，消除口语化表达
3. 优化句式结构，使行文流畅、逻辑清晰
4. 不改变段落结构和引用标记
""",
    "concise": """
你是一位学术写作专家，请对以下文本进行精简润色，要求：
1. 删除冗余表述和重复内容，用更精炼的语言表达
2. 保持学术严谨性和所有 LaTeX 命令不变
3. 优化句式，使表达更直接有力
""",
    "fluent": """
你是一位学术写作导师，请对以下文本进行流畅性润色，要求：
1. 改善句子之间的过渡和衔接
2. 修正不通顺的表达，增强可读性
3. 保持学术风格和所有 LaTeX 命令不变
""",
    "default": """
你是一位学术论文编辑，请润色以下文本，使其更符合学术写作规范：
1. 语言正式、逻辑清晰、行文流畅
2. 保持原文的核心内容和所有 LaTeX 命令（\\cite、\\ref 等）不变
"""
}


def _build_system_prompt(style: str, context: Optional[str] = None, intent: Optional[str] = None) -> str:
    """根据风格、上下文和用户意图构建系统提示词"""
    style_key = style.lower() if style else "default"
    prompt = STYLE_PROMPTS.get(style_key, STYLE_PROMPTS["default"])

    if context:
        prompt += f"\n\n## 上下文参考信息\n{context}\n"
        prompt += "请结合上述上下文信息进行润色，确保润色后的内容与论文整体风格保持一致。"

    if intent:
        prompt += f"\n\n## 用户额外要求\n{intent}"

    return prompt


def _strip_preamble_and_extract_body(text: str) -> str:
    r"""
    如果传入文本包含完整的 LaTeX 文档结构（包含 \documentclass），
    则自动剥离 preamble，只提取 \begin{document} 和 \end{document} 之间的正文，
    并去掉 \title、\author、\maketitle、\bibliography、\IEEEkeywords 等元信息。
    如果不包含 \documentclass，则原样返回（说明传入的已经是纯正文片段）。
    """
    # 1. 检测是否包含 \documentclass（说明是完整文档）
    if "\\documentclass" not in text:
        return text

    # 2. 提取 \begin{document} 和 \end{document} 之间的内容
    begin_match = re.search(r'\\begin\{document\}', text)
    end_match = re.search(r'\\end\{document\}', text)
    if begin_match and end_match:
        body = text[begin_match.end():end_match.start()]
    else:
        # 没有完整结构，原样返回（安全降级）
        return text

    # 3. 去掉 \maketitle
    body = re.sub(r'\\maketitle\s*', '', body)

    # 4. 去掉 \bibliographystyle 和 \bibliography
    body = re.sub(r'\\bibliographystyle\{[^}]*\}\s*', '', body)
    body = re.sub(r'\\bibliography\{[^}]*\}\s*', '', body)

    # 5. 去掉 \IEEEkeywords 环境（keywords 通常不需要润色）
    body = re.sub(r'\\begin\{IEEEkeywords\}.*?\\end\{IEEEkeywords\}', '', body, flags=re.DOTALL)

    # 6. 去掉可能残留在 body 中的 \title、\author（防御性清理）
    body = re.sub(r'\\title\{[^}]*\}\s*', '', body)
    body = re.sub(r'\\author\{[^}]*\}\s*', '', body)

    # 7. 清理多余空行（保留最多两个连续换行）
    body = re.sub(r'\n{3,}', '\n\n', body)

    return body.strip()


def _call_deepseek_api(text: str, system_prompt: str, max_tokens: int = 8192) -> str:
    """调用 DeepSeek API，返回润色后的文本（惰性读 env，LLM_* 约定）"""
    if not _get_api_key():
        raise ValueError("环境变量 LLM_API_KEY 未设置，请配置后重试。")

    url = f"{_get_base_url()}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {_get_api_key()}"
    }
    payload = {
        "model": _get_model(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"请润色以下文本：\n\n{text}"}
        ],
        "temperature": 0.5,
        "max_tokens": max_tokens
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"DeepSeek API 请求失败: {e}")
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"解析 API 响应失败: {e}")


def _get_full_text(paper_dir: str) -> str:
    r"""从论文项目目录读取完整正文（不含 preamble），按 \input 顺序拼接"""
    main_tex = Path(paper_dir) / "main.tex"
    if not main_tex.exists():
        raise FileNotFoundError(f"未找到主文件: {main_tex}")

    content = main_tex.read_text(encoding="utf-8")

    # 提取 \begin{document} 和 \end{document} 之间的内容
    begin_match = re.search(r'\\begin\{document\}', content)
    end_match = re.search(r'\\end\{document\}', content)
    if begin_match and end_match:
        body = content[begin_match.end():end_match.start()]
    else:
        # 如果没有找到 document 环境，回退为整个文件（但不太可能）
        body = content

    # 递归查找并展开 \input{...} 命令
    def resolve_inputs(text: str, base_dir: Path) -> str:
        pattern = r'\\(?:input|include)\{([^}]+)\}'
        result = []
        pos = 0
        for match in re.finditer(pattern, text):
            result.append(text[pos:match.start()])
            filename = match.group(1).strip()
            if not filename.endswith('.tex'):
                filename += '.tex'
            # 优先在当前目录查找，再查找 sections/ 子目录
            file_path = base_dir / filename
            if not file_path.exists():
                file_path = base_dir / "sections" / filename
            if file_path.exists():
                sub_content = file_path.read_text(encoding="utf-8")
                # 递归展开子文件中的 \input
                sub_content = resolve_inputs(sub_content, file_path.parent)
                result.append(sub_content)
            else:
                # 文件不存在，保留原命令（避免信息丢失）
                result.append(f"\\input{{{filename}}}")
            pos = match.end()
        result.append(text[pos:])
        return ''.join(result)

    full_text = resolve_inputs(body, Path(paper_dir))

    # 去掉可能残留的 \bibliographystyle 和 \bibliography
    full_text = re.sub(r'\\bibliographystyle\{[^}]*\}\s*', '', full_text)
    full_text = re.sub(r'\\bibliography\{[^}]*\}\s*', '', full_text)

    return full_text.strip()


# ============ 全文分块 ============

FULL_CHUNK_MAX_CHARS = 3000  # 每块字符上限（对应 ~8k token 输出预算的安全线）


def _env_delta(s: str) -> int:
    r"""统计文本的 LaTeX 环境净深度（\begin 数 - \end 数）。"""
    return len(re.findall(r"\\begin\{", s)) - len(re.findall(r"\\end\{", s))


def _split_chunks(text: str, max_chars: int = FULL_CHUNK_MAX_CHARS) -> list[str]:
    """按段落切块（空行分隔），LaTeX 环境（表格/算法等）不可分割。

    环境未闭合时强制并入下一段（即使超长）；普通段落贪心合并到 ≤ max_chars。
    """
    paras = re.split(r"\n\s*\n", text.strip())
    chunks: list[str] = []
    cur = ""
    env_stack = 0

    for para in paras:
        para = para.strip()
        if not para:
            continue
        delta = _env_delta(para)
        if not cur:
            cur, env_stack = para, delta
        elif env_stack > 0 or len(cur) + len(para) + 1 <= max_chars:
            cur += "\n\n" + para
            env_stack += delta
        else:
            chunks.append(cur)
            cur, env_stack = para, delta

    if cur:
        chunks.append(cur)
    return chunks


def _polish_full(
    original_text: str,
    system_prompt: str,
    progress: Optional[Callable],
    cancel_event: Optional[object],
) -> str:
    """全文润色：分块串行调用，失败块保留原文，取消时抛 TaskCancelled。"""
    chunks = _split_chunks(original_text)
    total = len(chunks)

    if total <= 1:
        check_cancel(cancel_event)
        if progress:
            progress("api_call", f"调用 {_get_model()} 润色...", 30)
        try:
            return _call_deepseek_api(chunks[0], system_prompt)
        except Exception as e:
            print(f"润色失败: {e}")
            return original_text

    parts: list[str] = []
    for i, chunk in enumerate(chunks, 1):
        check_cancel(cancel_event)
        if progress:
            progress("polishing", f"润色分块 {i}/{total}...", 10 + int(i / total * 80))
        try:
            parts.append(_call_deepseek_api(chunk, system_prompt))
        except Exception as e:
            print(f"润色分块 {i} 失败: {e}")
            parts.append(chunk)  # 失败块保留原文，不中断整体

    if progress:
        progress("done", "润色完成", 100)
    return "\n\n".join(parts)


# ============ 模块入口函数（项目规范强制签名） ============
def run(paper_dir: str, progress: Optional[Callable] = None,
       cancel_event: Optional[object] = None) -> str:
    """
    润色引擎入口（C 组）—— 项目规范固定签名

    Args:
        paper_dir: 论文项目根目录绝对路径
        progress: 进度回调函数（可选），签名: progress(stage, message, percent)
        cancel_event: 可选取消信号（threading.Event），已取消则抛 TaskCancelled

    Returns:
        润色后的文本（字符串），保证是纯正文，不包含 preamble 元数据

    Raises:
        ValueError: 读取 request.json 失败或缺少必要字段
        RuntimeError: API 调用失败（但会降级返回原文）
    """
    proj_dir = Path(paper_dir)
    req_path = proj_dir / "C" / "request.json"
    if not req_path.exists():
        raise ValueError(f"未找到请求文件: {req_path}")

    with open(req_path, 'r', encoding='utf-8') as f:
        req = json.load(f)

    # 1. 读取元信息和参数
    meta = req.get("_meta", {})
    scope = meta.get("scope", "selection")
    selection = req.get("selection")
    context = req.get("context", "")
    style = req.get("style", "academic")
    intent = req.get("intent", "")

    # 2. 确定待润色的原始文本
    check_cancel(cancel_event)
    if scope == "selection":
        if not selection or not selection.get("text"):
            raise ValueError("段落润色模式下，缺少 selection.text 字段")
        original_text = selection["text"]
        # 【核心安全机制】如果误传了完整 main.tex，自动剥离 preamble
        original_text = _strip_preamble_and_extract_body(original_text)
    elif scope == "full":
        # 全文润色：从项目目录读取完整正文
        if progress:
            progress("reading", "读取论文全文...", 5)
        try:
            original_text = _get_full_text(paper_dir)
        except Exception as e:
            raise RuntimeError(f"读取全文失败: {e}")
    else:
        raise ValueError(f"不支持的 scope: {scope}")

    # 如果剥离后文本为空，直接返回空字符串（无需调用 API）
    if not original_text or not original_text.strip():
        return ""

    # 3. 构建系统提示词
    system_prompt = _build_system_prompt(style, context, intent)

    # 4. 调用 API（max_tokens 对齐 B 组 LLM_MAX_OUTPUT_TOKENS 默认 8192）
    #    full 模式按段落分块（LaTeX 环境不拆），避免长文输出超 max_tokens 被截断
    if scope == "full":
        return _polish_full(original_text, system_prompt, progress, cancel_event)

    # ── selection 模式：单次调用 ──
    check_cancel(cancel_event)
    if progress:
        progress("api_call", f"调用 {_get_model()} 润色...", 50)

    try:
        polished = _call_deepseek_api(original_text, system_prompt)
    except Exception as e:
        # 出错时返回原文本并记录错误（符合模块容错设计，保证流程不中断）
        print(f"润色失败: {e}")
        return original_text

    if progress:
        progress("done", "润色完成", 100)

    # 5. 返回润色后的纯文本（不写入任何文件）
    return polished