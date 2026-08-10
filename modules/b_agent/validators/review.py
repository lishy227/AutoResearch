"""评审、修订、复审和最终交付门禁。"""

from __future__ import annotations

from typing import Any

from ..runtime import RunContext, ValidatorRegistry


def register_review_validators(registry: ValidatorRegistry) -> ValidatorRegistry:
    registry.register("review-report-quality", validate_review_report)
    registry.register("revision-roadmap-coverage", validate_revision_roadmap)
    registry.register("revision-completeness", validate_revision)
    registry.register("rereview-consistency", validate_rereview)
    registry.register("final-audit-gate", validate_final_audit)
    registry.register("handoff-contract", validate_handoff)
    return registry


def validate_review_report(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    if output["reviewer_role"] != inputs["reviewer_role"]:
        issues.append("输出 reviewer_role 与分配角色不一致")
    ids = [item["finding_id"] for item in output["findings"]]
    if len(ids) != len(set(ids)):
        issues.append("finding_id 重复")
    blocking = any(item["severity"] in {"major", "critical"} for item in output["findings"])
    if blocking and output["recommendation"] not in {"major_revision", "reject"}:
        issues.append("存在 major/critical 意见时不能建议 accept 或 minor_revision")
    severities = {item["severity"] for item in output["findings"]}
    recommendation = output["recommendation"]
    if "critical" not in severities and recommendation == "reject":
        issues.append("没有 critical 问题时 recommendation 不能为 reject")
    if "major" not in severities and "critical" not in severities and recommendation == "major_revision":
        issues.append("没有 major/critical 问题时 recommendation 不能为 major_revision")
    if severities <= {"suggestion"} and recommendation != "accept":
        issues.append("只有 suggestion 或没有问题时 recommendation 必须为 accept")
    return issues


def validate_revision_roadmap(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    findings = {
        item["finding_id"]: item
        for report in inputs["review_reports"]
        for item in report["findings"]
    }
    item_ids = [item["item_id"] for item in output["items"]]
    if len(item_ids) != len(set(item_ids)):
        issues.append("revision item_id 重复")
    covered = {finding_id for item in output["items"] for finding_id in item["source_finding_ids"]}
    unknown = covered - set(findings)
    if unknown:
        issues.append(f"路线图引用未知 finding: {', '.join(sorted(unknown))}")
    must_cover = {key for key, finding in findings.items() if finding["severity"] in {"major", "critical"}}
    if must_cover - covered:
        issues.append(f"路线图遗漏重要 finding: {', '.join(sorted(must_cover - covered))}")
    available = set(inputs["available_material_ids"])
    for item in output["items"]:
        if item["severity"] in {"major", "critical"} and not item["must_fix"]:
            issues.append(f"{item['item_id']} 为重要问题但未标记 must_fix")
        missing = set(item["required_materials"]) - available
        if missing and item["status"] != "blocked_by_materials":
            issues.append(f"{item['item_id']} 缺少材料时必须标记 blocked_by_materials")
        if not missing and item["status"] == "blocked_by_materials":
            issues.append(f"{item['item_id']} 所需材料均可用，不能标记 blocked_by_materials")
    severities = {item["severity"] for item in output["items"] if item["must_fix"]}
    decision = output.get("decision")
    if decision is None:
        return issues
    if "critical" in severities and decision not in {"major_revision", "reject"}:
        issues.append("存在 must-fix critical 项时 decision 必须为 major_revision 或 reject")
    elif "major" in severities and decision != "major_revision":
        issues.append("存在 must-fix major 项且无 critical 项时 decision 必须为 major_revision")
    elif not ({"critical", "major"} & severities) and "minor" in severities and decision != "minor_revision":
        issues.append("must-fix 项最高为 minor 时 decision 必须为 minor_revision")
    elif not ({"critical", "major", "minor"} & severities) and decision != "accept":
        issues.append("没有 must-fix 修订项时 decision 必须为 accept")
    return issues


def validate_revision(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    expected = {item["item_id"] for item in inputs["revision_roadmap"]["items"]}
    logs = {item["item_id"]: item for item in output["revision_log"]}
    responses = {item["item_id"]: item for item in output["responses"]}
    if expected != set(logs):
        issues.append("revision_log 未逐项覆盖路线图")
    if expected != set(responses):
        issues.append("responses 未逐项覆盖路线图")
    for item_id in expected & set(logs) & set(responses):
        if logs[item_id]["status"] != responses[item_id]["status"]:
            issues.append(f"{item_id} 的修订日志与作者回复状态不一致")
        if logs[item_id]["status"] == "completed" and not logs[item_id]["changed_locations"]:
            issues.append(f"{item_id} 标记完成但没有实际修改位置")
    return issues


def validate_rereview(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    routable_stages = {
        "RESEARCH_FRAMING",
        "EVIDENCE_COLLECTION",
        "EVIDENCE_SYNTHESIS",
        "PAPER_PLANNING",
        "DRAFTING",
        "REVIEW",
        "REVISION",
    }
    roadmap_items = {
        item["item_id"]: item for item in inputs["revision_roadmap"]["items"]
    }
    expected = set(roadmap_items)
    checks = {item["item_id"]: item for item in output["item_checks"]}
    if expected != set(checks):
        issues.append("复审未逐项检查修订路线图")
    unresolved = any(
        item["status"] == "unresolved"
        and roadmap_items.get(item["item_id"], {}).get("must_fix", True)
        for item in output["item_checks"]
    )
    new_blocker = any(item["severity"] in {"major", "critical"} for item in output["new_issues"])
    blocked = any(item["status"] == "blocked_by_materials" for item in output["item_checks"])
    if blocked and output["verdict"] != "blocked_by_materials" and not (unresolved or new_blocker):
        issues.append("存在材料阻断时复审 verdict 必须为 blocked_by_materials")
    if (unresolved or new_blocker) and output["verdict"] != "needs_revision":
        issues.append("存在未解决或新增重要问题时 verdict 必须为 needs_revision")
    if not blocked and not unresolved and not new_blocker and output["verdict"] != "pass":
        issues.append("所有项目解决且无新增重要问题时 verdict 必须为 pass")
    for item in output["item_checks"]:
        needs_route = item["status"] in {"unresolved", "blocked_by_materials"}
        if needs_route:
            if item.get("origin_stage") not in routable_stages:
                issues.append(f"{item['item_id']} requires a routable origin_stage")
            if not str(item.get("rerun_reason") or "").strip():
                issues.append(f"{item['item_id']} requires rerun_reason")
        elif item.get("origin_stage") or item.get("rerun_reason"):
            issues.append(f"{item['item_id']} must not include rerun routing fields")
    for index, item in enumerate(output["new_issues"], start=1):
        needs_route = item["severity"] in {"major", "critical"}
        label = item.get("problem") or f"new_issue_{index}"
        if needs_route:
            if item.get("origin_stage") not in routable_stages:
                issues.append(f"{label} requires a routable origin_stage")
            if not str(item.get("rerun_reason") or "").strip():
                issues.append(f"{label} requires rerun_reason")
        elif item.get("origin_stage") or item.get("rerun_reason"):
            issues.append(f"{label} must not include rerun routing fields")
    return issues


def validate_final_audit(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    if output["gates"]["latex_compiles"] != inputs["latex_compile_success"]:
        issues.append("最终审计的 LaTeX 编译状态与实际结果不一致")
    open_issues = output.get("open_issues", [])
    false_gates = {name for name, passed in output["gates"].items() if not passed}
    covered_gates = {item.get("gate") for item in open_issues}
    missing_issue_gates = false_gates - covered_gates
    if missing_issue_gates:
        issues.append(f"未通过的门禁必须提供可执行问题记录: {', '.join(sorted(missing_issue_gates))}")
    if output["verdict"] == "fail" and not open_issues:
        issues.append("最终审计失败时 open_issues 不能为空")
    if not inputs["latex_compile_success"]:
        compile_issues = [item for item in open_issues if item.get("gate") == "latex_compiles"]
        if not compile_issues:
            issues.append("LaTeX 编译失败必须生成 latex_compiles 问题")
        elif any(item.get("severity") not in {"major", "critical"} for item in compile_issues):
            issues.append("LaTeX 编译失败必须标记为 major 或 critical")
        diagnostics = inputs.get("latex_compile_report", {}).get("log", "")
        if compile_issues and diagnostics and not all(item.get("diagnostics") for item in compile_issues):
            issues.append("LaTeX 编译问题必须携带编译诊断")
    actual_critical = sum(item.get("severity") == "critical" for item in open_issues)
    actual_major = sum(item.get("severity") == "major" for item in open_issues)
    if output["critical_count"] != actual_critical:
        issues.append("critical_count 必须与 open_issues 中的 critical 数量一致")
    if output["major_count"] != actual_major:
        issues.append("major_count 必须与 open_issues 中的 major 数量一致")
    hard_pass = (
        output["critical_count"] == 0
        and output["major_count"] == 0
        and output["must_fix_closed"]
        and all(output["gates"].values())
        and inputs["rereview_report"].get("verdict") == "pass"
    )
    expected = "ready_for_handoff" if hard_pass else "fail"
    if output["verdict"] != expected:
        issues.append(f"硬门禁结果要求 verdict 为 {expected}")
    return issues


def validate_handoff(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    if inputs["final_audit"]["verdict"] != "ready_for_handoff":
        issues.append("最终审计未通过，不能交给 C")
    if output["run_id"] != inputs["run_id"]:
        issues.append("handoff run_id 与当前运行不一致")
    if output["quality_gates"] != inputs["final_audit"]["gates"]:
        issues.append("handoff quality_gates 必须原样继承 final_audit.gates")
    if output["open_issues"] != inputs["final_audit"].get("open_issues", []):
        issues.append("handoff open_issues 必须原样继承 final_audit.open_issues")
    required_protection = {"citation_keys", "labels_and_refs", "formulas", "numeric_results", "figure_and_table_data"}
    if any(output["protected_content"].get(key) is not True for key in required_protection):
        issues.append("科学内容保护项必须全部冻结")
    if not output["allowed_changes"]:
        issues.append("必须明确 C 允许修改的范围")
    return issues
