"""论文规划、草稿和完整性审计的确定性门禁。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..runtime import RunContext, ValidatorRegistry


def register_writing_validators(registry: ValidatorRegistry) -> ValidatorRegistry:
    registry.register("paper-plan-integrity", validate_paper_plan)
    registry.register("figure-spec-integrity", validate_figure_specs)
    registry.register("draft-integrity", validate_draft)
    registry.register("audit-report-consistency", validate_audit_report)
    return registry


def validate_figure_specs(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    planned = {item["figure_id"]: item for item in inputs["figure_plan"]}
    rendered_ids = [item["figure_id"] for item in output["figures"]]
    skipped_ids = [item["figure_id"] for item in output["skipped_figures"]]
    decided = rendered_ids + skipped_ids
    if len(decided) != len(set(decided)):
        issues.append("Each figure_id must be rendered or skipped exactly once")
    if set(decided) != set(planned):
        issues.append("Figure decisions must exactly cover the approved figure plan")
    for figure in output["figures"]:
        figure_id = figure["figure_id"]
        if figure["filename"] != f"{figure_id}.png":
            issues.append(f"{figure_id} filename must be {figure_id}.png")
        if figure_id not in planned:
            issues.append(f"{figure_id} is not in the approved figure plan")
            continue
        approved_sources = set(planned.get(figure_id, {}).get("data_source_ids", []))
        if not set(figure["data_source_ids"]).issubset(approved_sources):
            issues.append(f"{figure_id} uses an unapproved data source")
        series = figure["series"]
        if figure["type"] in {"bar", "grouped_bar"}:
            if not series or not figure["x_labels"]:
                issues.append(f"{figure_id} requires series and x_labels")
            if any(len(item["y"]) != len(figure["x_labels"]) for item in series):
                issues.append(f"{figure_id} series lengths must match x_labels")
            if figure["type"] == "bar" and len(series) != 1:
                issues.append(f"{figure_id} bar charts require exactly one series")
        if figure["type"] in {"line", "scatter"}:
            if not series or any(item["x"] and len(item["x"]) != len(item["y"]) for item in series):
                issues.append(f"{figure_id} x/y series lengths do not match")
        if figure["type"] == "heatmap":
            matrix = figure["matrix"]
            if not matrix or not figure["x_labels"] or not figure["y_labels"]:
                issues.append(f"{figure_id} heatmap requires matrix and axis labels")
            elif len(matrix) != len(figure["y_labels"]) or any(len(row) != len(figure["x_labels"]) for row in matrix):
                issues.append(f"{figure_id} heatmap dimensions do not match labels")
    return issues


def validate_paper_plan(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    known_claims = {item["claim_id"] for item in inputs["claims"]}
    required_claims = {item["claim_id"] for item in inputs["claims"] if item["status"] == "usable"}
    consumed = {claim for section in output["sections"] for claim in section.get("required_claim_ids", [])}
    exclusions = output.get("excluded_claims", [])
    excluded_ids = [item["claim_id"] for item in exclusions]
    excluded = set(excluded_ids)
    if len(excluded_ids) != len(excluded):
        issues.append("excluded_claims 存在重复 claim_id")
    unresolved = required_claims - consumed - excluded
    if unresolved:
        issues.append(f"存在既未分配章节也未显式排除的可用 claim: {', '.join(sorted(unresolved))}")
    if consumed - known_claims:
        issues.append(f"章节引用了未知 claim: {', '.join(sorted(consumed - known_claims))}")
    non_usable = {item["claim_id"] for item in inputs["claims"] if item["status"] != "usable"}
    if consumed & non_usable:
        issues.append(f"章节采用了非 usable claim: {', '.join(sorted(consumed & non_usable))}")
    if excluded - required_claims:
        issues.append(f"排除了未知或非 usable claim: {', '.join(sorted(excluded - required_claims))}")
    if consumed & excluded:
        issues.append(f"claim 不能同时分配章节和排除: {', '.join(sorted(consumed & excluded))}")
    # 注：不再要求“每个章节都必须直接挂 claim 或 source”。综述/结构性章节
    # （引言、讨论、结论）可以综合已接地的内容而不直接分配新 claim；真正的
    # 接地保证由上面“所有 usable claim 必须被分配章节或显式排除”提供。
    available_experiments = set(inputs["available_experiment_ids"])
    planned_experiments = {item for section in output["sections"] for item in section.get("required_experiment_ids", [])}
    if planned_experiments - available_experiments:
        issues.append(f"规划使用了不存在的实验: {', '.join(sorted(planned_experiments - available_experiments))}")
    figure_sources = {item for figure in output["figure_plan"] for item in figure["data_source_ids"]}
    if any(not figure["data_source_ids"] for figure in output["figure_plan"]):
        issues.append("图表计划存在无数据来源的图表")
    total_words = sum(section["target_words"] for section in output["sections"])
    minimum_words = inputs.get("word_budget_min", round(0.8 * inputs["target_words"]))
    maximum_words = inputs.get("word_budget_max", round(1.15 * inputs["target_words"]))
    if not minimum_words <= total_words <= maximum_words:
        issues.append(
            f"章节字数总和 {total_words} 必须位于硬范围 {minimum_words} 至 {maximum_words}；"
            f"目标值为 {inputs['target_words']}"
        )
    return issues


def validate_draft(inputs: dict[str, Any], output: dict[str, Any], context: RunContext) -> list[str]:
    issues: list[str] = []
    all_text = output["main_tex"] + "\n" + "\n".join(item["content"] for item in output["sections"])
    if re.search(r"\b(TODO|TBD|PLACEHOLDER)\b|待补充|占位符", all_text, re.IGNORECASE):
        issues.append("草稿包含占位符")
    allowed_keys = set(inputs["citation_keys"].values())
    cited = {key.strip() for group in re.findall(r"\\cite(?:\[[^]]*\])?\{([^}]+)\}", all_text) for key in group.split(",")}
    if cited - allowed_keys:
        issues.append(f"草稿使用了未知 citation key: {', '.join(sorted(cited - allowed_keys))}")
    if cited and not output.get("refs_bib", "").strip():
        issues.append("草稿包含引用但 refs_bib 为空")
    if cited and not re.search(r"\\bibliography\{|\\printbibliography", output["main_tex"]):
        issues.append("草稿包含引用但 main_tex 未加载参考文献")
    labels = set(re.findall(r"\\label\{([^}]+)\}", all_text))
    refs = set(re.findall(r"\\(?:ref|eqref|autoref)\{([^}]+)\}", all_text))
    available_figures = {
        item["figure_id"] for item in inputs.get("figure_specs", {}).get("figures", [])
    }
    graphic_refs = {
        Path(raw).stem
        for raw in re.findall(r"\\includegraphics(?:\[[^]]*\])?\{([^}]+)\}", all_text)
    }
    declared_figures = set(output.get("manifest", {}).get("figures", []))
    if graphic_refs != declared_figures:
        issues.append("LaTeX figure references must exactly match manifest.figures")
    if declared_figures - available_figures:
        issues.append(
            "Draft references figures without rendered specs: "
            + ", ".join(sorted(declared_figures - available_figures))
        )
    if refs - labels and not context.metadata.get("partial_draft"):
        issues.append(f"交叉引用缺少 label: {', '.join(sorted(refs - labels))}")
    required_claims = {claim for section in inputs["paper_plan"]["sections"] for claim in section["required_claim_ids"]}
    emitted = set(output["manifest"]["emitted_claim_ids"])
    if required_claims - emitted:
        issues.append(f"草稿未发出必需 claim: {', '.join(sorted(required_claims - emitted))}")
    allowed_experiments = {item["experiment_id"] for item in inputs["experiment_results"]}
    used = set(output["manifest"]["used_experiment_ids"])
    numeric_experiments = {
        item["experiment_id"] for item in output["manifest"]["numeric_claims"]
        if item.get("experiment_id")
    }
    unknown = (used | numeric_experiments) - allowed_experiments
    if unknown:
        issues.append(f"草稿使用了没有原始记录的实验: {', '.join(sorted(unknown))}")
    section_outputs = {item["section_id"]: item["content"] for item in output["sections"]}
    output_ids = [item["section_id"] for item in output["sections"]]
    if len(output_ids) != len(set(output_ids)):
        issues.append("草稿包含重复 section_id")
    filenames = [item.get("filename") for item in output["sections"] if item.get("filename")]
    if len(filenames) != len(set(filenames)):
        issues.append("草稿包含重复章节文件名")
    expected_sections = {item["section_id"] for item in inputs["paper_plan"]["sections"]}
    if not context.metadata.get("partial_draft") and set(output_ids) != expected_sections:
        issues.append("完整草稿的 sections 必须逐项覆盖论文计划")
    allowed_sources = set(inputs["citation_keys"])
    unknown_sources = set(output.get("manifest", {}).get("used_source_ids", [])) - allowed_sources
    if unknown_sources:
        issues.append(f"草稿 manifest 使用了未授权来源: {', '.join(sorted(unknown_sources))}")
    for contract in inputs["paper_plan"]["sections"]:
        content = section_outputs.get(contract["section_id"], "")
        actual = _prose_units(content)
        minimum = int(contract["target_words"] * 0.7)
        if actual < minimum:
            issues.append(
                f"{contract['section_id']} 篇幅不足: 实际约 {actual}，至少需要 {minimum}"
            )
        if str(inputs.get("language", "")).lower().startswith("zh"):
            heading = re.search(r"\\(?:sub)*section\*?\{([^}]*)\}", content)
            title = heading.group(1) if heading else ""
            if title and re.search(r"[A-Za-z]", title) and not re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", title):
                issues.append(f"{contract['section_id']} 标题必须使用中文，而不是纯英文标题: {title}")
    return issues


def _prose_units(latex: str) -> int:
    """Approximate English words plus CJK characters after removing LaTeX commands."""
    text = re.sub(r"\\[A-Za-z@]+(?:\[[^]]*\])?(?:\{[^{}]*\})?", " ", latex)
    cjk = re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", text)
    latin = re.findall(r"\b[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*\b", text)
    return len(cjk) + len(latin)


def validate_audit_report(_: dict[str, Any], output: dict[str, Any], __: RunContext) -> list[str]:
    issues: list[str] = []
    severities = ("info", "minor", "major", "critical")
    actual = {severity: sum(1 for check in output["checks"] if check["severity"] == severity) for severity in severities}
    if output["summary"] != actual:
        issues.append("审计 summary 与 checks 明细数量不一致")
    has_blocker = actual["major"] > 0 or actual["critical"] > 0
    if has_blocker and output["verdict"] != "fail":
        issues.append("存在 major/critical 问题时 verdict 必须为 fail")
    if not output["checks"] and output["verdict"] != "pass":
        issues.append("没有问题时 verdict 必须为 pass")
    if output["checks"] and not has_blocker and output["verdict"] != "pass_with_conditions":
        issues.append("仅存在 minor/info 问题时 verdict 必须为 pass_with_conditions")
    return issues
