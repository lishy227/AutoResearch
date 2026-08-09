"""autolib 工具注册表 — 将 LatexParser / DocGraph 暴露给 Skill 作为可调用的 function tool。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from ..providers.base import ToolDefinition


def _first_sentence(text: str, max_len: int = 200) -> str:
    if not text:
        return ""
    import re
    m = re.search(r"[.!?]\s+[A-Z一-鿿]", text)
    if m:
        return text[: m.start() + 1].strip()[:max_len]
    return text[:max_len].rsplit(" ", 1)[0].strip()


def _get_materialized_dir(store, run_id: str) -> Path | None:
    run_dir = store.run_dir(run_id)
    root = run_dir / ("revised_files" if (run_dir / "revised_files").exists() else "paper_files")
    return root if root.is_dir() else None


class AutolibToolRegistry:
    """包含所有 autolib 工具的定义与实现。"""

    def __init__(self, store, run_id: str):
        self._tools: dict[str, ToolDefinition] = {}
        self._impls: dict[str, Callable] = {}
        self._store = store
        self._run_id = run_id

        self._register(
            ToolDefinition(
                name="get_paper_outline",
                description="返回论文的完整章节骨架：每节的标题、层级、编号、字数，以及子节列表。不包含正文内容。"
                            "用于快速了解论文结构和各节篇幅分布。",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            ),
            self._get_paper_outline,
        )
        self._register(
            ToolDefinition(
                name="get_section_detail",
                description="返回指定章节的完整信息：标题、正文内容（纯文本）、层级、编号、labels、"
                            "cite 引用列表、ref 交叉引用列表、子节列表。",
                input_schema={
                    "type": "object",
                    "properties": {
                        "section_id": {
                            "type": "string",
                            "description": "章节标识符，可以是 label（如 'sec:method'）、"
                                           "编号前缀（如 '§2.3'）或自动生成的 id",
                        },
                    },
                    "required": ["section_id"],
                    "additionalProperties": False,
                },
            ),
            self._get_section_detail,
        )
        self._register(
            ToolDefinition(
                name="check_broken_crossrefs",
                description="检查论文中所有 \\ref{} 交叉引用，返回指向不存在的 label 的引用列表。"
                            "空列表表示所有交叉引用目标都存在。",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            ),
            self._check_broken_crossrefs,
        )
        self._register(
            ToolDefinition(
                name="check_missing_citations",
                description="检查论文中所有 \\cite{} 引用，返回在 .bib 文件中找不到对应条目的 cite key 列表。"
                            "空列表表示所有引用都有 bib 数据。",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            ),
            self._check_missing_citations,
        )
        self._register(
            ToolDefinition(
                name="get_section_neighbors",
                description="获取指定章节在文档树中的邻居信息：前一节、后一节、父节、兄弟节列表、"
                            "从根到当前节的路径。",
                input_schema={
                    "type": "object",
                    "properties": {
                        "section_id": {
                            "type": "string",
                            "description": "章节标识符（label、编号前缀或自动生成的 id）",
                        },
                    },
                    "required": ["section_id"],
                    "additionalProperties": False,
                },
            ),
            self._get_section_neighbors,
        )
        self._register(
            ToolDefinition(
                name="expand_section_context",
                description="展开指定章节的全部引用上下文：每个 \\cite 的文献标题/作者/年份/摘要首句，"
                            "每个 \\ref 的目标节标题和首句。用于了解一个章节引用了哪些文献和其他节。",
                input_schema={
                    "type": "object",
                    "properties": {
                        "section_id": {
                            "type": "string",
                            "description": "章节标识符（label、编号前缀或自动生成的 id）",
                        },
                    },
                    "required": ["section_id"],
                    "additionalProperties": False,
                },
            ),
            self._expand_section_context,
        )
        self._register(
            ToolDefinition(
                name="locate_section_by_line",
                description="根据文件路径和行号，定位光标所在的章节。用于将编译错误或审阅意见中的行号"
                            "映射到具体章节。",
                input_schema={
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "文件名或相对路径，如 'sections/method.tex' 或 'main.tex'",
                        },
                        "line_number": {
                            "type": "integer",
                            "description": "1-based 行号",
                        },
                    },
                    "required": ["file_path", "line_number"],
                    "additionalProperties": False,
                },
            ),
            self._locate_section_by_line,
        )
        self._register(
            ToolDefinition(
                name="list_all_labels_and_cites",
                description="返回论文中所有的 \\label 定义列表和所有去重后的 \\cite 引用 key 列表。"
                            "用于全局审查引用完整性。",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            ),
            self._list_all_labels_and_cites,
        )

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(self._tools.values())

    def execute(self, name: str, arguments: dict[str, Any]) -> str:
        impl = self._impls.get(name)
        if impl is None:
            return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)
        try:
            result = impl(**arguments) if arguments else impl()
        except Exception as exc:
            return json.dumps({"error": f"工具执行失败: {exc}"}, ensure_ascii=False)
        return json.dumps(result, ensure_ascii=False, default=str)

    def _register(self, definition: ToolDefinition, impl: Callable) -> None:
        self._tools[definition.name] = definition
        self._impls[definition.name] = impl

    # ══════════════════════════════════════════════════════════
    # 工具实现
    # ══════════════════════════════════════════════════════════

    def _get_paper_outline(self) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        def _build(nodes) -> list[dict]:
            result = []
            for node in nodes:
                result.append({
                    "title": node.title,
                    "depth": node.depth,
                    "id": node.id,
                    "number": node.number,
                    "char_count": node.char_count,
                    "children": _build(node.children),
                })
            return result

        return {"outline": _build(graph.outline())}

    def _get_section_detail(self, section_id: str) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        sec = graph.paper.lookup.get(section_id)
        if sec is None:
            return {"error": f"未找到章节: {section_id}", "available_ids": list(graph.paper.lookup.keys())[:20]}

        return {
            "section": {
                "title": sec.title,
                "content": sec.content[:2000] + ("…" if len(sec.content) > 2000 else ""),
                "depth": sec.depth,
                "number": sec.number,
                "id": sec.id,
                "labels": sec.labels,
                "cites": sec.cites,
                "refs": sec.refs,
                "file": sec.file,
                "line_start": sec.line_start,
                "line_end": sec.line_end,
                "child_count": len(sec.children),
                "child_ids": [child.id for child in sec.children],
            },
        }

    def _check_broken_crossrefs(self) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        broken = graph.broken_refs()
        return {"broken_refs": broken, "count": len(broken), "status": "ok" if not broken else "issues_found"}

    def _check_missing_citations(self) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        missing = graph.uncached_cites()
        return {"missing_citations": missing, "count": len(missing), "status": "ok" if not missing else "issues_found"}

    def _get_section_neighbors(self, section_id: str) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        neighbors = graph.section_neighbors(section_id)
        sec = graph.paper.lookup.get(section_id)
        if sec is None:
            return {"error": f"未找到章节: {section_id}"}

        return {
            "section_id": section_id,
            "prev": _section_ref(neighbors.get("prev")),
            "next": _section_ref(neighbors.get("next")),
            "parent": _section_ref(neighbors.get("parent")),
            "siblings": [_section_ref(s) for s in neighbors.get("siblings", [])],
            "path": neighbors.get("path", []),
        }

    def _expand_section_context(self, section_id: str) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        sec = graph.paper.lookup.get(section_id)
        if sec is None:
            return {"error": f"未找到章节: {section_id}"}

        ctx = graph.expand_context(sec)
        return {
            "section_id": section_id,
            "cite_summaries": [
                {
                    "key": cs.key,
                    "title": cs.title,
                    "authors_text": cs.authors_text,
                    "year": cs.year,
                    "first_sentence": cs.first_sentence,
                }
                for cs in ctx.cite_summaries
            ],
            "ref_summaries": [
                {
                    "label": rs.label,
                    "section_title": rs.section_title,
                    "section_id": rs.section_id,
                    "first_sentence": rs.first_sentence,
                }
                for rs in ctx.ref_summaries
            ],
        }

    def _locate_section_by_line(self, file_path: str, line_number: int) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        sec = graph.locate(file_path, line_number)
        if sec is None:
            return {"file_path": file_path, "line_number": line_number, "section": None}

        return {
            "file_path": file_path,
            "line_number": line_number,
            "section": {
                "title": sec.title,
                "id": sec.id,
                "depth": sec.depth,
                "line_start": sec.line_start,
                "line_end": sec.line_end,
            },
        }

    def _list_all_labels_and_cites(self) -> dict:
        graph = self._build_doc_graph()
        if graph is None:
            return {"error": "无法解析论文 LaTeX 文件"}

        return {
            "all_labels": graph.paper.all_labels,
            "all_cites": graph.paper.all_cites,
            "label_count": len(graph.paper.all_labels),
            "cite_count": len(graph.paper.all_cites),
        }

    def _build_doc_graph(self):
        """构建 DocGraph，失败返回 None。"""
        from autolib.latex_parser import LatexParser
        from autolib.doc_graph import DocGraph

        root = _get_materialized_dir(self._store, self._run_id)
        if root is None:
            return None

        main_tex = root / "main.tex"
        if not main_tex.exists():
            return None

        try:
            paper = LatexParser().parse_project(main_tex)
        except Exception:
            return None

        refs_bib = root / "refs.bib"
        bib_paths = [str(refs_bib)] if refs_bib.exists() else None
        return DocGraph(paper, bib_paths)


def _section_ref(sec) -> dict | None:
    if sec is None:
        return None
    return {
        "title": sec.title,
        "id": sec.id,
        "number": sec.number,
        "depth": sec.depth,
    }
