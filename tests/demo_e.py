"""
E 组工作流可视化验证
用法: python tests/demo_e.py
"""
import json, sys, shutil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules.e_workflow import run, _skill_registry

PROJ = Path("tasks/demo-paper")
E_DIR = PROJ / "E"

def heading(text):
    print(f"\n{'='*60}")
    print(f"  {text}")
    print(f"{'='*60}")

def show_result(result):
    print(f"""
  下一步: {result['next']}
  已完成: {result['done']}
  说明:   {result['notes']}
""")
    si = result.get("skills_to_invoke")
    if si:
        print(f"  待调用 Skill ({len(si['skills'])} 个):")
        for s in si["skills"]:
            info = _skill_registry.get(s)
            if info:
                print(f"    - {s} v{info.version}  [{info.category}]")
                print(f"      {info.description[:80]}...")
    gates = result.get("gates", [])
    if gates:
        print(f"\n  质量 Gate ({len(gates)} 道):")
        for g in gates:
            icon = {"pass": "[OK]", "warn": "[!!]", "fail": "[XX]"}[g["status"]]
            print(f"    {icon} {g['gate_id']} {g['name_zh']}  score={g['score']}")
            for issue in g.get("issues", [])[:2]:
                print(f"        {issue}")

# ═══════════════════════════════════════════════════════════
heading("E 组工作流引擎 — 全链路可视化验证")
print(f"""
  运行环境: Claude Code
  已注册 Skill: {len(_skill_registry.list_all())} 个
  论文项目: {PROJ}
""")

# ── Phase 1: idle ──
heading("Phase 1: idle（初始状态）")
E_DIR.mkdir(exist_ok=True)
(E_DIR / "request.json").write_text(json.dumps({
    "_meta": {"task": "workflow", "project": "my-paper"},
    "checkpoint": "idle",
    "trigger": "manual",
    "intent": "",
}, ensure_ascii=False), encoding="utf-8")

result = run(str(PROJ.resolve()))
show_result(result)

# ── Phase 2: draft_done ──
heading("Phase 2: draft_done（初稿完成 → 润色）")
(E_DIR / "request.json").write_text(json.dumps({
    "_meta": {"task": "workflow", "project": "my-paper"},
    "checkpoint": "draft_done",
    "trigger": "manual",
    "intent": "全文润色，补充引用",
}, ensure_ascii=False), encoding="utf-8")

result = run(str(PROJ.resolve()))
show_result(result)

# ── Phase 3: polish_done ──
heading("Phase 3: polish_done（润色完成 → 质量门禁）")
(E_DIR / "request.json").write_text(json.dumps({
    "_meta": {"task": "workflow", "project": "my-paper"},
    "checkpoint": "polish_done",
    "trigger": "manual",
    "intent": "",
}, ensure_ascii=False), encoding="utf-8")

result = run(str(PROJ.resolve()))
show_result(result)

# ── Phase 4: check_done ──
heading("Phase 4: check_done（检查完成 → 编译输出）")
(E_DIR / "request.json").write_text(json.dumps({
    "_meta": {"task": "workflow", "project": "my-paper"},
    "checkpoint": "check_done",
    "trigger": "manual",
    "intent": "",
}, ensure_ascii=False), encoding="utf-8")

result = run(str(PROJ.resolve()))
show_result(result)

# ── 清理 ──
shutil.rmtree(E_DIR)

# ── 状态机总结 ──
heading("流水线全景")
print("""
  idle ──────────────────────────→ generate
    │
    │  B 组生成初稿
    ▼
  draft_done ──────────────────────→ polish
    │
    │  nature-polishing (12步checklist)
    │  nature-citation (引用补充)
    │  nature-figure (图表审核)
    ▼
  polish_done ─────────────────────→ check
    │
    │  G1-G6 6道质量Gate
    │  nature-ref-verifier (引用验证)
    │  nature-statistics (统计审计)
    │  nature-data (数据声明)
    ▼
  check_done ──────────────────────→ compile
    │
    │  最终Gate验证
    │  nature-paper2ppt (可选)
    │  nature-paper-to-patent (可选)
    ▼
  [PDF 输出]
""")

print("验证完成。E 组工作流引擎正常运行。")
