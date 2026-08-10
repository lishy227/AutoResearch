# -*- coding: utf-8 -*-
"""autolib/tex_text.py 测试：LaTeX → 纯文本剥离，行号 1:1 保证。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from autolib.tex_text import latex_to_text


def _assert_lines_equal(in_text: str, out_text: str):
    """核心红线：输出行数 ≡ 输入行数。"""
    assert out_text.count("\n") == in_text.count("\n"), \
        f"行数不一致！输入 {in_text.count(chr(10))+1} 行，输出 {out_text.count(chr(10))+1} 行"


# ═══════════════════════════════════════════════════════════════
# 1. 行号红线
# ═══════════════════════════════════════════════════════════════

LINE_KEEP_CASES = [
    "纯文本行",
    "\\section{引言}\\label{sec:intro}",
    "\\begin{table}[h]",
    "A & B & C \\\\",
    "\\end{table}",
    "图像分类问题可形式化如下：给定输入图像$\\mathbf{x} \\in \\mathbb{R}^{H \\times W \\times C}$，",
    "\\begin{equation}\\label{eq:loss}",
    "\\mathcal{L}(\\theta) = -\\sum_{i=1}^{N} \\log p(y_i|\\mathbf{x}_i)",
    "\\end{equation}",
    "\\begin{algorithm}[h]",
    "\\State 输入图像$\\mathbf{x} \\in \\mathbb{R}^{H \\times W \\times 3}$",
    "\\For{阶段$s = 1$ \\textbf{to} $4$}",
    "\\end{algorithm}",
    "我们使用 \\textbf{CNN} 模型，效果显著\\cite{liu2021swin}。",
    "% 这是注释",
    "ResNet-50包含49个卷积层，其结构如表\\ref{tab:resnet50}所示。",
]


@pytest.mark.parametrize("line", LINE_KEEP_CASES)
def test_line_count_preserved(line):
    """任意单行输入 → 单行输出（行号 1:1）。"""
    out = latex_to_text(line)
    assert out.count("\n") == 0, f"单行不应产生换行: {out!r}"


def test_line_count_preserved_multi():
    """多行输入 → 多行输出，行数一致。"""
    text = "\n".join(LINE_KEEP_CASES)
    out = latex_to_text(text)
    _assert_lines_equal(text, out)


def test_blank_line_placeholder():
    """删除命令后的空行必须保留（占位）。"""
    text = "\\begin{equation}\n\\mathcal{L}(\\theta) = 0\n\\end{equation}\n正文"
    out = latex_to_text(text)
    _assert_lines_equal(text, out)
    lines = out.split("\n")
    assert lines[0] == "" and lines[1] == "" and lines[2] == ""
    assert lines[3] == "正文"


# ═══════════════════════════════════════════════════════════════
# 2. 规则转换正确性
# ═══════════════════════════════════════════════════════════════

def test_section_title_kept():
    assert latex_to_text("\\section{引言}\\label{sec:intro}") == "引言"
    assert latex_to_text("\\subsection{ResNet架构分析}\\label{subsec:resnet}") == "ResNet架构分析"


def test_format_commands_stripped():
    assert latex_to_text("我们使用 \\textbf{CNN} 模型") == "我们使用 CNN 模型"
    assert latex_to_text("\\emph{重要}内容") == "重要内容"


def test_citations_removed():
    assert latex_to_text("效果显著\\cite{liu2021swin}。") == "效果显著。"
    assert latex_to_text("见 \\ref{fig:arch} 和 \\eqref{eq:loss}") == "见 和"


def test_inline_math_removed():
    assert latex_to_text("$H$和$W$分别为高度和宽度") == "和分别为高度和宽度"
    assert latex_to_text("给定$\\mathbf{x} \\in \\mathbb{R}^{H}$") == "给定"


def test_math_env_removed_entirely():
    text = "公式如下：\n\\begin{equation}\\label{eq:loss}\n\\mathcal{L}(\\theta) = -\\sum \\log p\n\\end{equation}\n继续"
    out = latex_to_text(text)
    lines = out.split("\n")
    assert lines[0] == "公式如下："
    assert lines[1] == "" and lines[2] == "" and lines[3] == ""
    assert lines[4] == "继续"


def test_table_rows_kept():
    text = "\\begin{table}[h]\n\\centering\n阶段名称 & 输出尺寸 & 网络层配置 \\\\\nConv1 & 112$\\times$112 & 7$\\times$7 \\\\\n\\end{table}"
    out = latex_to_text(text)
    lines = out.split("\n")
    assert lines[0] == ""          # \begin{table} 行
    assert lines[1] == ""          # \centering
    assert "阶段名称" in lines[2] and "输出尺寸" in lines[2] and "网络层配置" in lines[2]
    assert "Conv1" in lines[3]
    assert lines[4] == ""          # \end{table}


def test_algorithm_lines_kept_text():
    text = "\\begin{algorithm}[h]\n\\State 输入图像$\\mathbf{x}$\n\\State 图块划分（Patch Partition）\n\\For{阶段$s = 1$}\n\\EndFor\n\\end{algorithm}"
    out = latex_to_text(text)
    lines = out.split("\n")
    assert "输入图像" in lines[1]      # \State 后的中文保留
    assert "图块划分（Patch Partition）" in lines[2]
    assert lines[3] == ""              # \For{...} 条件伪代码整删
    assert lines[4] == ""              # \EndFor
    assert lines[0] == "" and lines[5] == ""


def test_comment_removed():
    assert latex_to_text("精度高。% 这里需要优化") == "精度高。"
    assert "保留" in latex_to_text("折扣 30\\% 保留")  # \% 转义不误删


def test_bare_commands_removed():
    assert latex_to_text("\\centering 内容") == "内容"
    assert latex_to_text("\\maketitle") == ""


def test_special_symbols():
    assert latex_to_text("A & B \\\\") == "A B"
    assert latex_to_text("图~\\ref{fig:a}") == "图"


def test_generic_command_keeps_arg():
    assert latex_to_text("\\text{softmax}(x)") == "softmax(x)"
    assert latex_to_text("\\mathbb{R}^{H}") == "R^{H}"


def test_multi_space_compressed():
    assert latex_to_text("我们 \\textbf{使用}  模型") == "我们 使用 模型"


# ═══════════════════════════════════════════════════════════════
# 3. 基准样例：method.tex（最复杂混排文件）
# ═══════════════════════════════════════════════════════════════

def test_method_tex_benchmark():
    """cn-test-paper/sections/method.tex 真实样例：行号 1:1 + 关键文本保留。"""
    src = Path(__file__).resolve().parent.parent / "tasks" / "cn-test-paper" / "sections" / "method.tex"
    if not src.exists():
        pytest.skip("基准文件不存在")
    text = src.read_text(encoding="utf-8")
    out = latex_to_text(text)
    _assert_lines_equal(text, out)

    lines = out.split("\n")
    # 节标题保留
    assert lines[0] == "方法"
    assert "问题定义" in lines[2]
    # 公式环境整块删除（equation 行 + 内容行均为空）
    # 表格行保留文本
    joined = "\n".join(lines)
    assert "阶段名称" in joined and "输出尺寸" in joined
    assert "Conv1" in joined and "Conv2" in joined
    # 算法中文注释保留
    assert "图块划分" in joined and "线性嵌入" in joined
    # 关键中文正文保留
    assert "图像分类问题可形式化如下" in joined
    assert "残差连接使得梯度可以直接回传到浅层网络" in joined
    # LaTeX 命令不残留
    assert "\\section" not in joined
    assert "\\cite" not in joined and "\\label" not in joined
    assert "\\begin" not in joined and "\\end" not in joined
    # 行内公式已删（不残留 $）
    assert "$" not in joined
