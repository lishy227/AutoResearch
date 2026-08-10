"""
executor.py — SkillExecutor 核心编排器

职责:
  1. 加载技能（load_skill + manifest）
  2. 检测轴值（AxisResolver）
  3. 加载匹配碎片（AxisResolver.select_fragments）
  4. 注入论文上下文（PaperContextBuilder: DocGraph → formatted data）
  5. 组装最终 prompt
  6. 返回 ExecResult

依赖: DocGraph + context_builder → 论文数据
      loader + resolver → skill 碎片
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .schema import (
    SkillDef,
    AxisValue,
    ExecContext,
    FragmentInfo,
    ExecResult,
)
from .loader import load_skill, discover_skills
from .resolver import AxisResolver, filter_fragments_by_budget
from .context_builder import PaperContextBuilder

logger = logging.getLogger("autoresearch.nature_skills.executor")


# ── SkillInstance（一次加载后的可调用句柄）─────────────────


class SkillInstance:
    """已加载的 skill，可多次 prepare→assemble 或直接 execute。"""

    def __init__(
        self,
        skill_def: SkillDef,
        context_builder: PaperContextBuilder | None,
        resolver: AxisResolver,
    ):
        self.defn = skill_def
        self.context_builder = context_builder
        self.resolver = resolver

    def execute(
        self,
        *,
        user_input: str = "",
        section_id: str | None = None,
        section_title: str | None = None,
        explicit_axes: dict[str, str] | None = None,
        max_tokens: int = 8000,
    ) -> ExecResult:
        """调用一次 skill，完整执行：检测→加载→注入→组装。"""
        try:
            # 1. 检测轴值
            axes = self.resolver.detect_axes(
                user_input=user_input,
                explicit_axes=explicit_axes,
            )

            # 2. 加载匹配碎片
            fragments = self.resolver.select_fragments(axes, self.defn.skill_dir)

            # 3. 整理碎片文本 + 轴摘要
            static_parts = [f.content for f in fragments]
            axes_summary = ", ".join(f"{k}={v}" for k, v in axes.items())
            header = (
                f"# Skill: {self.defn.name}\n"
                f"# Axes: {axes_summary}\n"
                f"# SKILL.md 已加载，沿 manifest 路由加载 {len(fragments)} 个碎片\n"
            )
            static_content = header + "\n\n" + "\n\n".join(static_parts) + "\n\n"

            # 4. 论文上下文注入
            doc_content = ""
            if self.context_builder:
                if section_id or section_title:
                    ctx = self.context_builder.build_for_section(
                        section_id=section_id,
                        section_title=section_title,
                        text_content=user_input,
                        max_tokens=max_tokens,
                    )
                else:
                    ctx = self.context_builder.build_for_request(max_tokens)

                doc_parts = []
                if ctx["outline"]:
                    doc_parts.append(f"## 论文结构\n{ctx['outline']}")
                if ctx["section_content"]:
                    doc_parts.append(f"## 当前段落\n{ctx['section_content']}")
                if ctx["structural"]:
                    doc_parts.append(f"## 结构上下文\n{ctx['structural']}")
                if ctx["citations"]:
                    doc_parts.append(f"## 引用上下文\n{ctx['citations']}")
                if ctx["argument"]:
                    doc_parts.append(f"## 论证结构\n{ctx['argument']}")
                if ctx["health"]:
                    doc_parts.append(f"## 论文健康检查\n{ctx['health']}")

                doc_content = "\n\n".join(doc_parts)

            # 5. 裁剪 budget
            trimmed_static, trimmed_doc = filter_fragments_by_budget(
                fragments,
                static_content,
                doc_content,
                max_tokens=max_tokens,
            )

            # 6. 组装最终 prompt
            user_block = f"## 用户请求\n{user_input}" if user_input else ""
            prompt_parts = [trimmed_static]
            if trimmed_doc:
                prompt_parts.append(f"## 论文上下文\n{trimmed_doc}")
            if user_block:
                prompt_parts.append(user_block)

            full_prompt = "\n\n".join(prompt_parts)

            # 7. 返回
            ctx = ExecContext(
                skill_name=self.defn.name,
                detected_axes=axes,
                fragments_loaded=fragments,
                user_input=user_input,
                assembled_prompt=full_prompt,
                token_estimate=len(full_prompt),
            )

            return ExecResult(
                status="ok",
                prompt=full_prompt,
                skill_name=self.defn.name,
                detected_axes=axes,
                fragments_loaded=[
                    {"axis": f.axis_name, "value": f.axis_value,
                     "file": f.file_path, "chars": f.char_count}
                    for f in fragments
                ],
                token_estimate=len(full_prompt),
            )

        except Exception as e:
            logger.exception(f"Skill {self.defn.name} execution failed")
            return ExecResult(
                status="error",
                skill_name=self.defn.name,
                error=str(e),
            )


# ── SkillExecutor（入口编排器）─────────────────────────────


class SkillExecutor:
    """nature-skills 的统一执行器。

    用法:
        # 带 DocGraph
        from autolib.doc_graph import DocGraph
        executor = SkillExecutor(
            skills_dir="autolib/nature-skills/skills/",
            graph=graph,
            project_dir="tasks/my-paper",
        )
        result = executor.run("nature-polishing", user_input="Polish this paragraph...")

        # 不带 DocGraph（纯 skill 碎片加载）
        executor = SkillExecutor(skills_dir="...")
        result = executor.run("nature-academic-search", user_input="Search for papers")
    """

    def __init__(
        self,
        skills_dir: str | Path,
        graph=None,
        project_dir: str | Path | None = None,
    ):
        """
        Args:
            skills_dir: nature-skills 的 skills/ 目录路径
            graph: DocGraph 实例（可选，提供则注入论文上下文）
            project_dir: 论文项目目录（用于读 argument.md 等）
        """
        self.skills_dir = Path(skills_dir).resolve()
        self.graph = graph
        self.project_dir = Path(project_dir) if project_dir else None

        # 上下文构建器（仅在 graph 可用时初始化）
        self._context_builder: Optional[PaperContextBuilder] = None
        if graph is not None:
            try:
                self._context_builder = PaperContextBuilder(
                    graph=graph,
                    project_dir=self.project_dir,
                )
            except Exception as e:
                logger.warning(f"Failed to init PaperContextBuilder: {e}")

        # 内置技能缓存
        self._cache: dict[str, SkillInstance] = {}

    # ═══════════════════════════════════════════════════════════
    # 公开接口
    # ═══════════════════════════════════════════════════════════

    def list_skills(self) -> list[str]:
        """列出可调用的技能名（过滤 support 包）。"""
        SKIP = {"nature-shared"}
        return [s for s in discover_skills(self.skills_dir) if s not in SKIP]

    def load(self, skill_name: str) -> SkillInstance:
        """加载一个 skill，返回 SkillInstance（可多次 execute）。

        Args:
            skill_name: "nature-polishing" 或 "polishing"

        Returns:
            SkillInstance
        """
        cache_key = _normalize_skill_name(skill_name)
        if cache_key in self._cache:
            return self._cache[cache_key]

        # 通过 loader 加载
        sd = load_skill(skill_name, self.skills_dir)
        resolver = AxisResolver(sd)

        inst = SkillInstance(
            skill_def=sd,
            context_builder=self._context_builder,
            resolver=resolver,
        )
        self._cache[cache_key] = inst
        return inst

    def run(
        self,
        skill_name: str,
        *,
        user_input: str = "",
        section_id: str | None = None,
        section_title: str | None = None,
        explicit_axes: dict[str, str] | None = None,
        max_tokens: int = 8000,
    ) -> ExecResult:
        """一键执行：加载 + 执行。

        Args:
            skill_name: 技能名
            user_input: 用户输入文本
            section_id: 当前操作的 section ID
            section_title: 当前操作的 section 标题
            explicit_axes: 显式轴值覆盖
            max_tokens: token 预算

        Returns:
            ExecResult
        """
        try:
            inst = self.load(skill_name)
        except FileNotFoundError as e:
            return ExecResult(status="error", skill_name=skill_name, error=str(e))

        return inst.execute(
            user_input=user_input,
            section_id=section_id,
            section_title=section_title,
            explicit_axes=explicit_axes,
            max_tokens=max_tokens,
        )

    def run_multi(
        self,
        skill_names: list[str],
        *,
        user_input: str = "",
        section_id: str | None = None,
        section_title: str | None = None,
        explicit_axes: dict[str, str] | None = None,
        max_tokens_per: int = 8000,
    ) -> list[ExecResult]:
        """批量执行多个 skill。"""
        return [
            self.run(
                name,
                user_input=user_input,
                section_id=section_id,
                section_title=section_title,
                explicit_axes=explicit_axes,
                max_tokens=max_tokens_per,
            )
            for name in skill_names
        ]

    def preview(self, skill_name: str) -> dict:
        """预览一个 skill 的定义、manifest 轴和可用碎片。"""
        try:
            inst = self.load(skill_name)
        except FileNotFoundError as e:
            return {"error": str(e)}

        sd = inst.defn
        axes_info = {}
        for name, ad in sd.axes.axes.items():
            axes_info[name] = {
                "values": ad.values,
                "default": ad.default,
                "detect": ad.detect,
                "files_count": sum(len(v) for v in ad.files.values()),
            }

        return {
            "name": sd.name,
            "version": sd.version,
            "description": sd.description,
            "manifest_axes": axes_info,
            "always_load": sd.axes.always_load[:5],
            "on_demand_refs": list(sd.axes.references_on_demand.keys()),
            "skill_md_chars": len(sd.skill_md_content),
        }


# ═══════════════════════════════════════════════════════════
# 工具
# ═══════════════════════════════════════════════════════════

def _normalize_skill_name(name: str) -> str:
    """标准化 skill 名称用于缓存。"""
    n = name.strip().lower()
    if not n.startswith("nature-"):
        n = f"nature-{n}"
    return n
