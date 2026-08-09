"""
context_builder.py — 从 DocGraph 提取数据，按 nature-skill 需要的格式注入

核心集成点:
  DocGraph + context_svc → PaperContextBuilder
    → 论文骨架 (outline)
    → 结构上下文 (neighbors, path)
    → 引用摘要 (cite/ref summary)
    → argument.md
    → 健康检查 (broken refs, uncached cites)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from autolib.doc_graph import DocGraph

logger = logging.getLogger("autoresearch.nature_skills.context_builder")


# ── 格式化常量 ─────────────────────────────────────────────

SECTION_PREFIX = "- "
SECTION_INDENT = "  "


class PaperContextBuilder:
    """将 DocGraph 数据格式化为 nature-skill 可用的上下文字段。

    每次 skill 执行时，调用 build_for_section() 生成当前段的上下文包。
    build_for_request() 在不需要定位段（如写新节、审稿）时使用。
    """

    def __init__(
        self,
        graph: DocGraph,
        project_dir: str | Path | None = None,
    ):
        self.graph = graph
        self.project_dir = Path(project_dir) if project_dir else Path(graph.paper.main_file).parent

    # ═══════════════════════════════════════════════════════════
    # 公开接口
    # ═══════════════════════════════════════════════════════════

    def build_for_section(
        self,
        section_id: str | None = None,
        section_title: str | None = None,
        text_content: str = "",
        max_tokens: int = 6000,
    ) -> dict:
        """基于当前段构建上下文包。

        Args:
            section_id: Section ID，如 "sec:intro"
            section_title: Section 标题（备选定位方式）
            text_content: 正在操作的文本段
            max_tokens: token 预算上限

        Returns:
            {
                "outline": "...",          # 论文骨架
                "section_content": "...",  # 当前段原文
                "structural": "...",       # 结构上下文
                "citations": "...",        # 引用摘要
                "argument": "...",         # argument.md
                "health": "...",           # 健康检查
                "token_estimate": 1234,
            }
        """
        section = self._resolve(section_id, section_title)

        return {
            "outline": self._build_outline(section, max_tokens // 5),
            "section_content": self._build_section_content(section, text_content),
            "structural": self._build_structural(section),
            "citations": self._build_citations(section, max_tokens // 3),
            "argument": self._build_argument(max_tokens // 5),
            "health": self._build_health(),
            "token_estimate": 0,  # 调用方估算
        }

    def build_for_request(self, max_tokens: int = 4000) -> dict:
        """不依赖当前段的通用上下文包。

        用于生成初稿、审稿、提案等不需要光标定位的场景。
        """
        return {
            "outline": self._build_outline(None, max_tokens // 3),
            "section_content": "",
            "structural": "",
            "citations": "",
            "argument": self._build_argument(max_tokens // 3),
            "health": self._build_health(),
            "token_estimate": 0,
        }

    def build_outline_only(self, max_chars: int = 2000) -> str:
        """仅论文骨架。极轻量。"""
        return self._build_outline(None, max_chars)

    # ═══════════════════════════════════════════════════════════
    # 内部：定位 Section
    # ═══════════════════════════════════════════════════════════

    def _resolve(self, section_id: str | None, section_title: str | None):
        """从 id 或标题查找 Section。"""
        if section_id:
            sec = self.graph.ref_target(section_id)
            if sec:
                return sec
            # 也查 lookup
            sec = self.graph.paper.lookup.get(section_id)
            if sec:
                return sec
        if section_title:
            for sec in self.graph.paper.all_sections:
                if section_title.lower() in sec.title.lower():
                    return sec
        return None

    # ═══════════════════════════════════════════════════════════
    # 内部：格式构建
    # ═══════════════════════════════════════════════════════════

    def _build_outline(self, current_section, max_chars: int) -> str:
        """论文骨架文本。标记当前节。"""
        try:
            nodes = self.graph.outline()
        except Exception:
            return "(论文结构不可用)"

        lines = []
        current_id = current_section.id if current_section else ""

        def _walk(nodes, indent=0):
            for node in nodes:
                prefix = "  " * indent
                marker = " ◀" if node.id == current_id else ""
                lines.append(
                    f"{prefix}- {node.number} {node.title}"
                    f"{marker} [{node.char_count:,} 字符]"
                )
                _walk(node.children, indent + 1)

        _walk(nodes)
        text = "\n".join(lines)

        if len(text) > max_chars:
            text = text[:max_chars] + "\n... (截断)"

        return text

    def _build_section_content(self, section, text_content: str) -> str:
        """当前段原文。"""
        if text_content:
            return text_content
        if section:
            return section.content
        return ""

    def _build_structural(self, section) -> str:
        """结构上下文：位置、父节、兄弟节。"""
        if not section:
            return ""
        try:
            neighbors = self.graph.section_neighbors(section.id)
        except Exception:
            return ""

        lines = []
        path = neighbors.get("path", [])
        if path:
            lines.append(f"位置: {' > '.join(path)}")

        parent = neighbors.get("parent")
        if parent:
            lines.append(f"所属: {parent.title}")

        siblings = neighbors.get("siblings", [])
        if siblings:
            titles = [s.title for s in siblings[:5]]
            lines.append(f"同级: {', '.join(titles)}")

        prev_s = neighbors.get("prev")
        next_s = neighbors.get("next")
        if prev_s:
            lines.append(f"前节: {prev_s.title}")
        if next_s:
            lines.append(f"后节: {next_s.title}")

        return "\n".join(lines)

    def _build_citations(self, section, max_chars: int) -> str:
        """引用摘要：cite 信息 + ref 目标。"""
        if not section:
            return ""
        try:
            ctx = self.graph.expand_context(section)
        except Exception:
            return ""

        lines = []

        if ctx.cite_summaries:
            lines.append("引用文献:")
            for c in ctx.cite_summaries:
                parts = [f"  [{c.key}] {c.title}"]
                if c.authors_text and c.year:
                    parts.append(f"  {c.authors_text} ({c.year})")
                if c.first_sentence:
                    parts.append(f"  → {c.first_sentence[:150]}")
                lines.append("\n".join(parts))

        if ctx.ref_summaries:
            lines.append("交叉引用:")
            for r in ctx.ref_summaries:
                lines.append(f"  \\ref{{{r.label}}} → {r.section_title}" +
                             (f": {r.first_sentence[:100]}" if r.first_sentence else ""))

        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n... (截断)"

        return text

    def _build_argument(self, max_chars: int) -> str:
        """读取 argument.md（论文论证结构）。"""
        if not self.project_dir:
            return ""
        arg_path = self.project_dir / "argument.md"
        if not arg_path.exists():
            return ""
        try:
            text = arg_path.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > max_chars:
                text = text[:max_chars] + "\n... (截断)"
            return text
        except Exception:
            return ""

    def _build_health(self) -> str:
        """健康检查：broken refs / uncached cites。"""
        notes = []
        try:
            broken = self.graph.broken_refs()
            if broken:
                notes.append(f"⚠ {len(broken)} 个悬空引用: {', '.join(broken[:8])}")
            uncached = self.graph.uncached_cites()
            if uncached:
                notes.append(f"⚠ {len(uncached)} 个引用缺 Bib 条目: {', '.join(uncached[:8])}")
        except Exception:
            pass
        return "\n".join(notes) if notes else ""
