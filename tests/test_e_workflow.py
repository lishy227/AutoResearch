# -*- coding: utf-8 -*-
"""E 组（e_workflow）测试：6 道 Gate + 工作流状态机 + 阻断逻辑。

重点覆盖 2026-08-09 修复的 Gate 阻断语义：
- Gate 有 fail → next 回退到 retry_next（check_done→check / polish_done→polish）
- gate_blocked=True + blocked_gates 列出未通过的 Gate
- notes 不再出现"全部 Gate 通过"与"未通过 Gate: G1"并存的矛盾文案

纯本地执行：Gate 全部为确定性正则/解析检查，不触网、不调 LLM。
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.e_workflow import WorkflowEngine, run as e_run

# ═══════════════════════════════════════════════════════════════
# 测试论文构造器
# ═══════════════════════════════════════════════════════════════

MAIN_TEX = r"""\documentclass{article}
\title{Test Paper}
\author{Test Author}
\begin{document}
\input{sections/intro.tex}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
"""

# >500 字符且带引用 → G1 长章节无引用检查通过
HEALTHY_INTRO = (
    "\\section{Introduction}\n"
    "Deep learning has become the dominant paradigm for image classification, "
    "object detection, and semantic segmentation in recent years. Convolutional "
    "networks capture local spatial patterns through hierarchical feature "
    "extraction, while transformer architectures model long-range dependencies "
    "with self-attention mechanisms. A systematic comparison of these two "
    "families of models is essential for practitioners who must select an "
    "appropriate architecture under real-world constraints such as limited "
    "compute budgets and small annotated datasets. This paper reviews the "
    "evolution of both paradigms and reports experimental evidence on several "
    "benchmarks. The key findings are summarized in \\cite{dummy2024}.\n"
)

# >500 字符但无任何引用 → G1 长章节无引用检查触发
NO_REF_INTRO = (
    "\\section{Introduction}\n"
    "Deep learning has become the dominant paradigm for image classification, "
    "object detection, and semantic segmentation in recent years. Convolutional "
    "networks capture local spatial patterns through hierarchical feature "
    "extraction, while transformer architectures model long-range dependencies "
    "with self-attention mechanisms. A systematic comparison of these two "
    "families of models is essential for practitioners who must select an "
    "appropriate architecture under real-world constraints such as limited "
    "compute budgets and small annotated datasets. This paper reviews the "
    "evolution of both paradigms and reports experimental evidence on several "
    "benchmarks.\n"
)

REFS_BIB = """@article{dummy2024,
  author = {Doe, John},
  title = {A Dummy Reference},
  journal = {Test Journal},
  year = {2024}
}
"""


def build_paper(tmp_path, *, with_bib: bool, with_cite: bool) -> Path:
    """构造最小论文项目，返回项目目录。"""
    paper = tmp_path / "paper"
    sections = paper / "sections"
    sections.mkdir(parents=True)
    (paper / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    intro = HEALTHY_INTRO if with_cite else NO_REF_INTRO
    (sections / "intro.tex").write_text(intro, encoding="utf-8")
    if with_bib:
        (paper / "refs.bib").write_text(REFS_BIB, encoding="utf-8")
    return paper


# ═══════════════════════════════════════════════════════════════
# 1. Gate 阻断核心语义
# ═══════════════════════════════════════════════════════════════

def test_check_done_all_pass_advances_to_compile(tmp_path):
    """check_done + 全部 Gate 通过 → next=compile，无阻断。"""
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    engine = WorkflowEngine(str(paper), checkpoint="check_done")
    r = engine.execute()

    assert r["next"] == "compile"
    assert r["gate_blocked"] is False
    assert r["blocked_gates"] == []
    assert "gates_6" in r["done"]
    assert "全部 Gate 通过" in r["notes"]
    # 各 Gate 全部 passed
    assert all(g["passed"] for g in r["gates"])


def test_check_done_gate_fail_blocks_and_retries_check(tmp_path):
    """check_done + G1 fail（无 refs.bib + 长章节无引用）→ next 回退 check。"""
    paper = build_paper(tmp_path, with_bib=False, with_cite=False)
    engine = WorkflowEngine(str(paper), checkpoint="check_done")
    r = engine.execute()

    assert r["next"] == "check"          # 不再放行 compile
    assert r["gate_blocked"] is True
    assert r["blocked_gates"] == ["G1"]  # 只有 G1 未通过
    assert "流转被阻断" in r["notes"]
    assert "未通过: G1" in r["notes"]
    assert "全部 Gate 通过" not in r["notes"]  # 不再自相矛盾
    # gates 明细里 G1 标 fail，其余通过
    g1 = next(g for g in r["gates"] if g["gate_id"] == "G1")
    assert g1["passed"] is False
    assert g1["status"] == "fail"
    assert len([g for g in r["gates"] if g["passed"]]) == 5


def test_polish_done_gate_fail_retries_polish(tmp_path):
    """polish_done + Gate fail → next 回退 polish（不是前进到 check）。"""
    paper = build_paper(tmp_path, with_bib=False, with_cite=False)
    engine = WorkflowEngine(str(paper), checkpoint="polish_done")
    r = engine.execute()

    assert r["next"] == "polish"
    assert r["gate_blocked"] is True
    assert r["blocked_gates"] == ["G1"]


def test_polish_done_all_pass_advances_to_check(tmp_path):
    """polish_done + 全部 Gate 通过 → next=check。"""
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    engine = WorkflowEngine(str(paper), checkpoint="polish_done")
    r = engine.execute()

    assert r["next"] == "check"
    assert r["gate_blocked"] is False


# ═══════════════════════════════════════════════════════════════
# 2. 不跑 Gate 的阶段不受影响
# ═══════════════════════════════════════════════════════════════

def test_idle_stage_no_gates(tmp_path):
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    r = WorkflowEngine(str(paper), checkpoint="idle").execute()

    assert r["next"] == "generate"
    assert r["gates"] == []
    assert r["gate_blocked"] is False
    assert r["blocked_gates"] == []


def test_draft_done_stage_no_gates(tmp_path):
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    r = WorkflowEngine(str(paper), checkpoint="draft_done").execute()

    assert r["next"] == "polish"
    assert r["gates"] == []
    assert r["gate_blocked"] is False


def test_unknown_checkpoint_falls_back_to_idle(tmp_path):
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    r = WorkflowEngine(str(paper), checkpoint="nonsense").execute()

    assert r["next"] == "generate"


# ═══════════════════════════════════════════════════════════════
# 3. 意图解析不影响阻断语义
# ═══════════════════════════════════════════════════════════════

def test_intent_resolves_skills_but_gate_block_still_applies(tmp_path):
    paper = build_paper(tmp_path, with_bib=False, with_cite=False)
    engine = WorkflowEngine(str(paper), checkpoint="check_done", intent="全文润色")
    r = engine.execute()

    assert r["gate_blocked"] is True
    assert r["next"] == "check"          # 意图只改 skill 列表，不改阻断结果
    assert "nature-polishing" in r["skills_to_invoke"]["skills"]


def test_intent_resolves_skills_when_passing(tmp_path):
    paper = build_paper(tmp_path, with_bib=True, with_cite=True)
    engine = WorkflowEngine(str(paper), checkpoint="check_done", intent="引用验证")
    r = engine.execute()

    assert r["gate_blocked"] is False
    assert r["next"] == "compile"
    assert "nature-citation" in r["skills_to_invoke"]["skills"]


# ═══════════════════════════════════════════════════════════════
# 4. run() 入口：request.json → result.json 全链路
# ═══════════════════════════════════════════════════════════════
def test_run_entry_writes_result_json(tmp_path):
    paper = build_paper(tmp_path, with_bib=False, with_cite=False)
    e_dir = paper / "E"
    e_dir.mkdir()
    req = {
        "_meta": {"task": "workflow", "project": "paper",
                  "paper_dir": str(paper), "created_at": "2026-08-09T00:00:00Z"},
        "checkpoint": "check_done",
        "trigger": "manual",
        "intent": "",
    }
    (e_dir / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8")

    result = e_run(str(paper))

    # 返回值
    assert result["next"] == "check"
    assert result["gate_blocked"] is True
    assert result["blocked_gates"] == ["G1"]

    # result.json 落盘且与返回值一致
    saved = json.loads((e_dir / "result.json").read_text(encoding="utf-8"))
    assert saved["next"] == result["next"]
    assert saved["gate_blocked"] is True
    assert saved["blocked_gates"] == ["G1"]
    assert saved["gates"][0]["gate_id"] == "G1"
# ═══════════════════════════════════════════════════════════════
# 5. SkillRegistry 裁剪：只注册 4 个内嵌实体
# ═══════════════════════════════════════════════════════════════

from modules.e_workflow import _skill_registry

ENTITIES = {"nature-academic-search", "nature-citation", "nature-polishing", "nature-reviewer"}


def test_registry_only_has_entities():
    names = {s.name for s in _skill_registry.list_all()}
    assert names == ENTITIES


def test_resolve_intent_never_returns_phantom():
    """任何意图解析结果都必须是注册实体。"""
    for intent in ["统计", "专利", "阅读", "绘图", "数据声明", "下载论文", "实验记录"]:
        resolved = _skill_registry.resolve_intent(intent)
        assert all(r in ENTITIES for r in resolved), f"{intent} → {resolved}"


def test_resolve_intent_citation_verification_maps_to_citation():
    """引用验证意图并入 nature-citation（原 ref-verifier 无实体）。"""
    assert "nature-citation" in _skill_registry.resolve_intent("引用验证")


def test_pipeline_run_skills_all_entities():
    for cp in ["idle", "draft_done", "polish_done", "check_done"]:
        for skill in WorkflowEngine.PIPELINE[cp]["run_skills"]:
            assert skill in ENTITIES, f"{cp} 引用无实体 skill: {skill}"
