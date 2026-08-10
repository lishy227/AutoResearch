"""
autolib.nature_skills — SkillExecutor 包装层

将 nature-skills 仓库（17 个纯 prompt 碎片）包装为可编程 API，
通过 DocGraph + context_svc 注入论文上下文，供 AutoResearch 模块统一调用。

用法:
    from autolib.nature_skills import SkillExecutor
    from autolib.doc_graph import DocGraph

    graph = DocGraph(paper, ["refs.bib"])
    executor = SkillExecutor(
        skills_dir="autolib/nature-skills/skills/",
        graph=graph,
        project_dir="tasks/my-paper",
    )

    # 直接执行
    result = executor.run("nature-polishing", text="The results shows that...")

    # 或分步调用（先预览再执行）
    skill = executor.load("nature-writing")
    ctx = skill.prepare(paper_type="research", section="intro")
    prompt = ctx.assemble(user_input="Write an introduction about LLM agents")
    print(prompt)
"""

from .executor import SkillExecutor, SkillInstance
from .schema import (
    SkillDef,
    AxisValue,
    ExecContext,
    FragmentInfo,
    ExecResult,
)

__all__ = [
    "SkillExecutor",
    "SkillInstance",
    "SkillDef",
    "AxisValue",
    "ExecContext",
    "FragmentInfo",
    "ExecResult",
]
