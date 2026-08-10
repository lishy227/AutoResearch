"""
schema.py — SkillExecutor 的数据模型定义
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# ── 轴值（Axis）：manifest.yaml 中声明的维度 ──────────────

AxisValue = str  # 如 "research", "abstract", "nature", "zh-to-en"


@dataclass
class AxisDef:
    """manifest.yaml 中声明的单个轴。

    name:     轴名，如 "paper_type", "section", "language", "journal", "workflow"
    values:   合法值列表（manifest 的 allowed）
    default:  默认值
    detect:   自动检测提示（manifest 的 detect 字段）
    files:    每个值映射的文件路径（文件碎片）
              {value: [file_path, ...], "always_load": [...]}
    """

    name: str
    values: list[str]
    default: str = ""
    detect: str = ""
    files: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class ManifestAxes:
    """解析后的 manifest.yaml 轴定义集合。"""

    axes: dict[str, AxisDef] = field(default_factory=dict)
    always_load: list[str] = field(default_factory=list)
    references_on_demand: dict[str, str] = field(default_factory=dict)


# ── Skill 定义 ─────────────────────────────────────────────

@dataclass
class SkillDef:
    """一个 nature-skill 的完整定义（从 SKILL.md + manifest.yaml 合并而来）。"""

    name: str
    description: str
    version: str = ""
    author: str = ""
    skill_dir: str = ""  # 磁盘上技能目录的绝对路径
    axes: ManifestAxes = field(default_factory=ManifestAxes)
    skill_md_content: str = ""  # SKILL.md 原始文本
    manifest_content: str = ""  # manifest.yaml 原始文本


# ── 加载的静态碎片 ──────────────────────────────────────────

@dataclass
class FragmentInfo:
    """一次执行中加载的一个静态碎片文件。"""

    axis_name: str  # 所属轴名，如 "paper_type", "always_load"
    axis_value: str  # 轴值，如 "research"，always_load 则为 ""
    file_path: str  # 碎片文件路径
    content: str  # 文本内容
    char_count: int = 0


# ── 执行上下文（一次 skill 调用的完整状态）─────────────────

@dataclass
class ExecContext:
    """一次 skill 执行的所有上下文数据。"""

    # ── 轴值检测结果 ──
    detected_axes: dict[str, AxisValue] = field(default_factory=dict)

    # ── 已加载的碎片 ──
    fragments_loaded: list[FragmentInfo] = field(default_factory=list)

    # ── 论文上下文（来自 DocGraph） ──
    paper_outline: Optional[str] = None  # 论文骨架文本
    current_section_content: str = ""  # 当前操作的段落/节内容
    structural_context: str = ""  # 结构上下文（父/子/兄弟）
    citation_summaries: str = ""  # 引用摘要
    argument_md: str = ""  # argument.md 内容
    health_notes: str = ""  # broken refs / uncached cites 笔记

    # ── 最终拼装结果 ──
    assembled_prompt: str = ""  # 完整 prompt

    # ── 元信息 ──
    token_estimate: int = 0
    skill_name: str = ""
    user_input: str = ""


# ── 执行结果 ───────────────────────────────────────────────

@dataclass
class ExecResult:
    """executor.run() 的返回结果。"""

    status: str  # "ok" | "error" | "blocked_by_materials"
    prompt: str = ""  # 拼装好的完整 prompt
    skill_name: str = ""
    detected_axes: dict[str, AxisValue] = field(default_factory=dict)
    fragments_loaded: list[dict] = field(default_factory=list)
    token_estimate: int = 0
    notes: str = ""
    error: str = ""
    # 结构化输出（如果 skill 产出 schema 约束的数据）
    structured: Optional[dict[str, Any]] = None
