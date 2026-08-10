"""
tex_text.py — LaTeX → 纯文本 逐行剥离器（去格式化，保留文本内容）

职责边界：
  - 纯函数转换器：输入 LaTeX 文本字符串，输出可读纯文本字符串
  - 不访问文件系统，不关心上游是谁（doc_graph / merge_svc / 用户选中片段）
  - 供 D 组语言检查等消费方使用：LLM 只看到文本内容，物理上接触不到 LaTeX 命令

核心保证（设计红线）：
  **输出行数 ≡ 输入行数**，逐行 1:1 处理。消费方拿到的行号直接对齐原文，
  无需任何映射。删除命令后行内可能为空，但空行必须保留占位。

处理规则：
  - 注释（% ...）删除
  - 行内公式 $...$、\\(...\\)、\\[...\\]、$$...$$ 删除（公式不检查）
  - 数学环境（equation/align/gather/eqnarray/multline/displaymath/math）整块删除，
    包括 \\begin{...}/\\end{...} 边界行（环境状态逐行跟踪）
  - 引用命令 \\cite/\\ref/\\label/\\url/\\href/\\footnote 等直接删除
  - 节标题 \\section{引言} → 引言（保留标题文本）
  - 格式命令 \\textbf{CNN} → CNN（去命令，保留参数）
  - 算法命令：\\State 保留其后文本；\\For/\\If/\\While 等条件伪代码整删
  - \\begin{xxx}/\\end{xxx} 边界行删除；表格内容行保留（去 & 和 \\\\）
  - 通用 \\command{...} → 保留参数；无参数 \\command → 删除
  - \\\\ → 空格，& → 空格，~ → 空格，多余空格压缩

用法:
    from autolib.tex_text import latex_to_text
    plain = latex_to_text(tex_source)
"""

from __future__ import annotations

import re

# ═══════════════════════════════════════════════════════════════
# 正则（顺序敏感：先特殊后通用）
# ═══════════════════════════════════════════════════════════════

# 注释：% 到行尾（忽略 \% 转义）
_COMMENT_RE = re.compile(r"(?<!\\)%.*$")
# LaTeX 转义特殊字符：\% \_ \# \$ \{ \} → 原字符；\& → &（后随 & 分隔符处理）
_ESCAPED_CHAR_RE = re.compile(r"\\([%&#_${}])")

# 行内公式：$...$（非贪婪，支持连续公式 $H$和$W$）
_INLINE_MATH_RE = re.compile(r"\$[^$]*?\$")
# \(...\) 与 \[...\]
_PAREN_MATH_RE = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]")
# 单行成对 $$...$$
_DISPLAY_MATH_RE = re.compile(r"\$\$.*?\$\$", re.S)
# 单独 $$ 行
_BARE_DISPLAY_RE = re.compile(r"^\s*\$\$\s*$")

# 数学环境（整块删除）
_MATH_ENV_START_RE = re.compile(
    r"\\begin\{(equation|align|gather|eqnarray|multline|displaymath|math)\*?\}"
)
_MATH_ENV_END_RE = re.compile(
    r"\\end\{(equation|align|gather|eqnarray|multline|displaymath|math)\*?\}"
)
# 显示公式 \[ 单独行（跨行公式边界）
_DISPLAY_OPEN_RE = re.compile(r"(?<!\\)\\\[")
_DISPLAY_CLOSE_RE = re.compile(r"(?<!\\)\\\]")

# 引用类命令：整删（含可选参数）
_CITE_RE = re.compile(
    r"\\(?:cite(?:t|p|alt|alp|author|year)?|nocite|ref|eqref|pageref|"
    r"autoref|[Cc]ref|label|url|href|footnote)"
    r"\s*(?:\[[^\]]*\])?\s*\{[^}]*\}"
)

# 节标题命令：保留参数（标题文本）
_SECTION_RE = re.compile(
    r"\\(?:chapter|(?:sub)*section|paragraph|subparagraph)\*?\s*\{([^}]*)\}"
)

# 格式命令：保留参数
_FORMAT_RE = re.compile(
    r"\\(?:textbf|textit|texttt|textsc|emph|underline|mathbf|mathit|"
    r"mathrm|mathsf|mathtt)\s*\{([^}]*)\}"
)

# 算法伪代码命令：\State 保留其后文本；条件类整删
_STATE_RE = re.compile(r"\\State\s*")
_ALGO_CTRL_RE = re.compile(
    r"\\(?:For|If|While|Repeat|EndFor|EndIf|EndWhile|EndRepeat|"
    r"Else|ElseIf|Comment|Require|Ensure|Procedure|Function|Return)\b"
    r"[^{]*(\{[^}]*\})?"
)

# 环境边界行（含可选参数如 \begin{table}[h]）
_ENV_BOUNDARY_RE = re.compile(
    r"\\begin\{[^}]*\}(?:\[[^\]]*\])?|\\end\{[^}]*\}"
)

# 通用带参数命令：\cmd[...]{...} → 参数
_GENERIC_CMD_RE = re.compile(r"\\([a-zA-Z@]+)\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
# 无参数命令
_BARE_CMD_RE = re.compile(r"\\([a-zA-Z@]+)\*?(?![a-zA-Z@])")

# 特殊符号
_LINEBREAK_RE = re.compile(r"\\\\")
_AMP_RE = re.compile(r"&")
_TILDE_RE = re.compile(r"~")
_SPACE_RE = re.compile(r"[ \t]{2,}")


# ═══════════════════════════════════════════════════════════════
# 公开接口
# ═══════════════════════════════════════════════════════════════

def latex_to_text(text: str) -> str:
    """LaTeX 源码 → 纯文本（行数 1:1 保持）。

    Args:
        text: LaTeX 文本（可为整个文件、节内容或选中片段）

    Returns:
        纯文本。每行与输入行一一对应（空行占位），行号可直接复用。
    """
    if not text:
        return text

    lines = text.split("\n")
    out: list[str] = []
    in_math_env = False
    in_display = False  # \[ 跨行显示公式

    for line in lines:
        # ── 数学环境状态机（整块删除，公式不检查）──
        if in_math_env:
            if _MATH_ENV_END_RE.search(line):
                in_math_env = False
            out.append("")
            continue
        m_start = _MATH_ENV_START_RE.search(line)
        if m_start:
            in_math_env = True
            out.append("")
            continue

        # ── 跨行显示公式 \[ ... \] ──
        if in_display:
            if _DISPLAY_CLOSE_RE.search(line):
                in_display = False
            out.append("")
            continue
        if _DISPLAY_OPEN_RE.search(line) and not _DISPLAY_CLOSE_RE.search(line):
            in_display = True
            out.append("")
            continue

        out.append(_process_line(line))

    return "\n".join(out)


def _process_line(line: str) -> str:
    """单行转换：去注释/公式/引用/命令，保留文本，行内 1:1。"""
    # 1. 注释
    line = _COMMENT_RE.sub("", line)
    # 1b. LaTeX 转义字符还原（\% → %，否则残留被 LLM 放进 JSON 会成非法转义）
    line = _ESCAPED_CHAR_RE.sub(r"\1", line)
    # 2. 公式（行内 $...$、\(...\)、\[...\]、$$...$$、单独 $$ 行）
    line = _BARE_DISPLAY_RE.sub("", line)
    line = _DISPLAY_MATH_RE.sub("", line)
    line = _PAREN_MATH_RE.sub("", line)
    line = _INLINE_MATH_RE.sub("", line)
    # 3. 引用类命令整删
    line = _CITE_RE.sub("", line)
    # 4. 节标题：保留标题文本
    line = _SECTION_RE.sub(r"\1", line)
    # 5. 格式命令：保留参数
    line = _FORMAT_RE.sub(r"\1", line)
    # 6. 算法命令：\State 留文本；条件类整删
    line = _ALGO_CTRL_RE.sub("", line)
    line = _STATE_RE.sub("", line)
    # 7. 环境边界行
    line = _ENV_BOUNDARY_RE.sub("", line)
    # 8. 通用带参数命令 → 参数；无参数命令 → 删除
    line = _GENERIC_CMD_RE.sub(r"\2", line)
    line = _BARE_CMD_RE.sub("", line)
    # 9. 特殊符号与空格清理
    line = _LINEBREAK_RE.sub(" ", line)
    line = _AMP_RE.sub(" ", line)
    line = _TILDE_RE.sub(" ", line)
    line = _SPACE_RE.sub(" ", line)
    return line.strip()


__all__ = ["latex_to_text"]
