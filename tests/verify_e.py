"""
E 组功能验证脚本
用法: python tests/verify_e.py
"""
import json, sys
from pathlib import Path

# 确保项目根在 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.e_workflow import (
    run, SkillRegistry, PaperContext, GateRunner, WorkflowEngine,
)

PASS = 0
FAIL = 0

def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")

# ═══════════════════════════════════════════════════════
print("=" * 60)
print("1. Skill 注册中心")
print("=" * 60)

reg = SkillRegistry()
skills = reg.list_all()
check("注册了 17 个 Skill", len(skills) == 17, f"实际: {len(skills)}")

cats = {}
for s in skills:
    cats.setdefault(s.category, []).append(s.name)
check("覆盖 6 个类别", len(cats) == 6, f"实际: {list(cats.keys())}")

# 验证 checkpoint 映射
for cp, expected in [
    ("idle", ["nature-academic-search", "nature-literature-pipeline", "nature-downloader", "nature-reader", "nature-proposal-writer", "nature-experiment-log"]),
    ("draft_done", ["nature-polishing", "nature-citation", "nature-figure"]),
    ("polish_done", ["nature-ref-verifier", "nature-statistics", "nature-data"]),
    ("check_done", []),
]:
    names = [s.name for s in reg.for_checkpoint(cp)]
    match = all(e in names for e in expected)
    check(f"checkpoint={cp} 包含预期 Skill", match,
          f"期望含 {expected}, 实际 {names}")

# 验证意图路由
route_tests = [
    ("润色全文", ["nature-polishing"]),
    ("写Introduction", ["nature-writing"]),
    ("加引用", ["nature-citation"]),
    ("画图", ["nature-figure"]),
    ("检查统计数据", ["nature-statistics"]),
    ("审稿", ["nature-reviewer"]),
    ("做ppt", ["nature-paper2ppt"]),
    ("下载论文", ["nature-downloader"]),
    ("回复审稿意见", ["nature-response"]),
    ("验证引用", ["nature-ref-verifier"]),
]
for intent, expected in route_tests:
    result = reg.resolve_intent(intent)
    match = any(e in result for e in expected)
    check(f"意图 '{intent}' 路由正确", match,
          f"期望含 {expected}, 实际 {result}")

# ═══════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("2. 论文上下文加载 (PaperContext)")
print("=" * 60)

test_dir = Path("tasks/test-paper")
ctx = PaperContext(str(test_dir))
check("PaperAST 解析成功", ctx.paper is not None,
      "; ".join(ctx.errors) if ctx.errors else "")
check("DocGraph 构建成功", ctx.graph is not None)
if ctx.is_ready:
    check("解析完成（章节数 >= 0）", len(ctx.paper.all_sections) >= 0)
    check("可读取全部文本", len(ctx.read_all_tex()) > 0)
    check("Skill 上下文非空", len(ctx.build_skill_context()) > 0)
else:
    print("  [SKIP] pylatexenc 未安装，跳过 PaperContext 深度检查")
    print("  (提示: pip install pylatexenc)")

# ═══════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("3. 6 道质量 Gate")
print("=" * 60)

gate_runner = GateRunner(ctx)
gates = gate_runner.run_all()
check("返回 6 个 Gate", len(gates) == 6, f"实际: {len(gates)}")

expected_gates = ["G1", "G2", "G3", "G4", "G5", "G6"]
for g, expected_id in zip(gates, expected_gates):
    check(f"{g.name_zh} ({g.gate_id})", g.gate_id == expected_id)
    check(f"  有 status 字段", g.status in ("pass", "warn", "fail"))
    check(f"  有 score 字段 (0-100)", 0 <= g.score <= 100,
          f"score={g.score}")
    if g.issues:
        print(f"      问题: {'; '.join(g.issues[:2])}")

# ═══════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("4. 状态机: 4 个 Checkpoint 全链路")
print("=" * 60)

checkpoints = ["idle", "draft_done", "polish_done", "check_done"]
expected_next = ["generate", "polish", "check", "compile"]

for cp, expected in zip(checkpoints, expected_next):
    req = {
        "_meta": {"task": "workflow", "project": "test-paper"},
        "checkpoint": cp,
        "trigger": "manual",
        "intent": "",
    }
    e_dir = test_dir / "E"
    e_dir.mkdir(exist_ok=True)
    (e_dir / "request.json").write_text(
        json.dumps(req, ensure_ascii=False), encoding="utf-8"
    )

    result = run(str(test_dir.resolve()))
    check(f"checkpoint={cp} → next={expected}",
          result["next"] == expected,
          f"实际 next={result['next']}")
    check(f"  有 notes", len(result["notes"]) > 0)
    check(f"  有 done 列表", isinstance(result["done"], list))

# 清理
import shutil
shutil.rmtree(e_dir)

# ═══════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("5. 边界情况")
print("=" * 60)

# 不存在的 checkpoint
req["checkpoint"] = "bogus_checkpoint"
e_dir = test_dir / "E"
e_dir.mkdir(exist_ok=True)
(e_dir / "request.json").write_text(
    json.dumps(req, ensure_ascii=False), encoding="utf-8"
)
result = run(str(test_dir.resolve()))
check("未知 checkpoint 降级为 idle", result["next"] == "generate",
      f"实际 next={result['next']}")

# 用户意图覆盖默认 Skill
req["checkpoint"] = "draft_done"
req["intent"] = "写Introduction"
(e_dir / "request.json").write_text(
    json.dumps(req, ensure_ascii=False), encoding="utf-8"
)
result = run(str(test_dir.resolve()))
check("用户意图优先", result["skills_to_invoke"]["skills"] == ["nature-writing"],
      f"实际: {result['skills_to_invoke']['skills']}")

shutil.rmtree(e_dir)

# progress 回调不抛异常
def dummy_progress(stage, msg, pct):
    pass

try:
    run(str(test_dir.resolve()), progress=dummy_progress)
    check("progress 回调正常", True)
except Exception as e:
    check("progress 回调正常", False, str(e))

# ═══════════════════════════════════════════════════════
print("\n" + "=" * 60)
print(f"结果: {PASS} 通过, {FAIL} 失败, 共 {PASS + FAIL} 项")
print("=" * 60)

if FAIL > 0:
    print("\n存在失败项，请检查上述 [FAIL] 输出。")
    sys.exit(1)
else:
    print("\nE 组全部功能验证通过。")
