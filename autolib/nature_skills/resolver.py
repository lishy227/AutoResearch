"""
resolver.py — 轴值检测 + 碎片选择

根据用户输入和论文上下文，自动推断 manifest.yaml 中各轴的值，
并选择需要加载的静态碎片文件。
"""

from __future__ import annotations

import re
import logging
from pathlib import Path
from typing import Optional

from .schema import (
    SkillDef,
    AxisDef,
    ManifestAxes,
    FragmentInfo,
)

logger = logging.getLogger("autoresearch.nature_skills.resolver")


# ── 轴值检测器 ────────────────────────────────────────────


class AxisResolver:
    """检测用户请求的轴值，选择匹配的碎片。"""

    # 关键词 → 轴值映射（覆盖所有 nature-* skill 的 manifest）
    _DETECTORS: dict[str, dict[str, list[str]]] = {
        "paper_type": {
            "research": ["research", "full paper", "original", "实证", "研究论文"],
            "methods": ["method", "methods", "methodology", "方法", "新方法"],
            "hypothesis": ["hypothesis", "假设", "假说", "hypothesis-driven"],
            "algorithmic": ["algorithm", "algorithmic", "model", "算法", "架构"],
            "review": ["review", "survey", "综述", "literature review"],
        },
        "section": {
            "abstract": ["abstract", "摘要"],
            "intro": ["introduction", "intro", "background", "引言", "介绍", "背景"],
            "related-work": ["related work", "related", "相关工作"],
            "method": ["method", "methods", "methodology", "approach", "方法", "方法学"],
            "experiments": ["experiment", "experiments", "evaluation", "results", "实验", "评估", "结果"],
            "results": ["result", "results", "实验", "结果"],
            "discussion": ["discussion", "讨论"],
            "conclusion": ["conclusion", "总结", "结论"],
            "title": ["title", "标题"],
        },
        "language": {
            "en": ["en", "english", "英文", "英语"],
            "zh-to-en": ["zh-to-en", "zh to en", "中译英", "中文转英文", "中翻英"],
        },
        "journal": {
            "nature": ["nature", "nature journal", "nature系列"],
            "nat-comms": ["nature communications", "nat commun", "nat comms"],
            "generic": ["generic", "一般", "通用"],
        },
        "task": {  # for nature-writing
            "manuscript": ["manuscript", "draft", "write", "草稿", "撰写"],
            "submission-package": ["submission", "投稿包", "first submission", "初次投稿"],
        },
        "focus": {  # for nature-lang-check
            "grammar": ["grammar", "语法"],
            "spelling": ["spelling", "拼写"],
            "tense": ["tense", "时态"],
            "logic": ["logic", "逻辑"],
        },
        "workflow": {  # for nature-academic-search
            "multi-source-search": ["search", "检索", "搜索"],
            "citation-verification": ["verify", "verify citations", "核对引用"],
            "strict-other-citation-impact-audit": ["strict other", "他引", "严格他引", "influential citer", "citation metric"],
            "mesh-strategy": ["mesh", "pubmed search"],
            "citation-file-mgmt": ["convert", "export", "nbib", "ris"],
            "reference-mgmt": ["bibtex", "reference manager"],
        },
    }

    def __init__(self, skill: SkillDef):
        self.skill = skill

    # ═══════════════════════════════════════════════════════════
    # 公开接口
    # ═══════════════════════════════════════════════════════════

    def detect_axes(
        self,
        user_input: str = "",
        explicit_axes: Optional[dict[str, str]] = None,
    ) -> dict[str, str]:
        """检测所有轴的取值。

        Args:
            user_input: 用户原始输入文本
            explicit_axes: 用户显式指定的轴值（优先级最高）
                {"paper_type": "research", "section": "intro", ...}

        Returns:
            {轴名: 轴值, ...}
        """
        explicit_axes = explicit_axes or {}
        result: dict[str, str] = {}

        for axis_name, axis_def in self.skill.axes.axes.items():
            # 1. 优先使用显式指定
            if axis_name in explicit_axes:
                val = explicit_axes[axis_name]
                if val in axis_def.values:
                    result[axis_name] = val
                    continue
                # 也接受短名（如 "intro" → "introduction"）
                matched = self._fuzzy_match(val, axis_def.values)
                if matched:
                    result[axis_name] = matched
                    continue

            # 2. 从用户输入关键词推断
            detected = self._detect_from_text(axis_name, user_input, axis_def.values)
            if detected:
                result[axis_name] = detected
                continue

            # 3. 使用默认值
            if axis_def.default:
                result[axis_name] = axis_def.default
                continue

            # 4. 使用第一个值
            if axis_def.values:
                result[axis_name] = axis_def.values[0]

        return result

    def select_fragments(
        self,
        axes: dict[str, str],
        skill_dir: str | Path,
    ) -> list[FragmentInfo]:
        """根据检测到的轴值，选择需要加载的碎片文件。

        Returns:
            [FragmentInfo, ...]，按 always_load → 轴碎片顺序
        """
        skill_dir = Path(skill_dir)
        fragments: list[FragmentInfo] = []

        # 1. always_load 碎片
        for rel_path in self.skill.axes.always_load:
            full_path = (skill_dir / rel_path).resolve()
            if full_path.exists() and full_path.is_file():
                content = self._read_fragment(full_path)
                fragment = FragmentInfo(
                    axis_name="always_load",
                    axis_value="",
                    file_path=str(full_path),
                    content=content,
                    char_count=len(content),
                )
                fragments.append(fragment)

        # 2. 按轴值加载匹配的碎片
        for axis_name, axis_value in axes.items():
            axis_def = self.skill.axes.axes.get(axis_name)
            if not axis_def:
                continue

            file_patterns = axis_def.files.get(axis_value, [])
            if not file_patterns:
                # 也检查 axis_value 在 files dict 中是否有匹配
                for key, patterns in axis_def.files.items():
                    if axis_value.startswith(key) or key.startswith(axis_value):
                        file_patterns = patterns
                        break

            for rel_path in file_patterns:
                full_path = (skill_dir / rel_path).resolve()
                if full_path.exists() and full_path.is_file():
                    content = self._read_fragment(full_path)
                    fragment = FragmentInfo(
                        axis_name=axis_name,
                        axis_value=axis_value,
                        file_path=str(full_path),
                        content=content,
                        char_count=len(content),
                    )
                    fragments.append(fragment)

        return fragments

    # ═══════════════════════════════════════════════════════════
    # 内部
    # ═══════════════════════════════════════════════════════════

    def _detect_from_text(self, axis_name: str, text: str, valid_values: list[str]) -> Optional[str]:
        """从用户输入中检测轴值。"""
        if not text:
            return None

        text_lower = text.lower()
        detectors = self._DETECTORS.get(axis_name, {})

        for value, keywords in detectors.items():
            if value in valid_values:
                for kw in keywords:
                    if kw.lower() in text_lower:
                        return value

        # 兜底：看 valid_values 是否有匹配输入的关键词
        for v in valid_values:
            if v.lower() in text_lower:
                return v

        return None

    @staticmethod
    def _fuzzy_match(value: str, candidates: list[str]) -> Optional[str]:
        v = value.lower().strip()
        for c in candidates:
            if v == c:
                return c
            if v in c or c in v:
                return c
        return None

    @staticmethod
    def _read_fragment(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            logger.warning(f"Failed to read fragment {path}: {e}")
            return f"[unable to load: {path.name}]"


# ── 碎片过滤器（按 token 预算控制上下文长度）──────────────


def filter_fragments_by_budget(
    fragments: list[FragmentInfo],
    static_content: str,       # 已合并的静态碎片文本
    doc_content: str,          # 已合并的论文上下文文本
    max_tokens: int,
    token_ratio: float = 0.25,  # 中文字符→token 换算（保守）
) -> tuple[str, str]:
    """在 token 预算内裁剪静态碎片和论文上下文。

    Returns:
        (trimmed_static, trimmed_doc)
    """
    budget_chars = int(max_tokens / token_ratio)

    static_chars = len(static_content)
    doc_chars = len(doc_content)

    if static_chars + doc_chars <= budget_chars:
        return static_content, doc_content

    # 优先保留静态碎片（skill 的工作流指令）
    if static_chars >= budget_chars:
        return static_content[:budget_chars] + "\n... [静态碎片截断]", ""

    doc_budget = budget_chars - static_chars
    if doc_chars > doc_budget:
        doc_content = doc_content[:doc_budget] + "\n... [论文上下文截断]"

    return static_content, doc_content
