"""研究阶段不能只依赖 Prompt 的真实性与追踪性门禁。"""

from __future__ import annotations

import math
from typing import Any

from ..runtime import RunContext, ValidatorRegistry


def build_research_validators() -> ValidatorRegistry:
    registry = ValidatorRegistry()
    registry.register("research-question-quality", validate_research_question)
    registry.register("literature-search-plan-quality", validate_search_plan)
    registry.register("search-results-integrity", validate_search_results)
    registry.register("source-verification-integrity", validate_source_verification)
    registry.register("evidence-traceability", validate_evidence_traceability)
    return registry


def validate_search_plan(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    normalized = [item["query"].strip().casefold() for item in output["queries"]]
    if len(normalized) != len(set(normalized)):
        issues.append("检索式重复")
    if output["year_from"] and output["year_to"] and output["year_from"] > output["year_to"]:
        issues.append("检索年份下限不能晚于上限")
    forbidden = ("doi.org/", "http://", "https://")
    if any(any(token in query for token in forbidden) for query in normalized):
        issues.append("检索计划不得伪造或预填论文 URL/DOI")
    return issues


def validate_research_question(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    question = output["research_question"].strip().lower()
    if question in {"todo", "tbd", "research question", "待定"}:
        issues.append("研究问题仍是占位符")
    if output["methodology"]["type"] != inputs["paper_type"]:
        issues.append("方法类型与用户指定的论文类型不一致")
    if inputs["paper_type"] == "empirical" and not output["methodology"]["data_requirements"]:
        issues.append("实证研究必须声明数据需求")
    return issues


def validate_search_results(inputs: dict[str, Any], output: dict[str, Any], _: RunContext) -> list[str]:
    issues: list[str] = []
    ids = [item["source_id"] for item in output["candidates"]]
    if len(ids) != len(set(ids)):
        issues.append("候选来源 source_id 重复")
    if len(output["candidates"]) < inputs["minimum_sources"]:
        issues.append(f"候选来源少于要求的 {inputs['minimum_sources']} 条")
    for item in output["candidates"]:
        if not any([item.get("doi"), item.get("arxiv_id"), item.get("url")]):
            issues.append(f"{item['source_id']} 缺少 DOI、arXiv ID 或 URL")
    return issues


def validate_source_verification(inputs: dict[str, Any], output: dict[str, Any], context: RunContext) -> list[str]:
    issues: list[str] = []
    sources = output["sources"]
    candidates = {item["source_id"]: item for item in inputs.get("candidates", [])}
    ids = [item["source_id"] for item in sources]
    if len(ids) != len(set(ids)):
        issues.append("核验来源 source_id 重复")
    if candidates and set(ids) != set(candidates):
        issues.append("核验输出必须逐项覆盖输入候选，且不得新增或遗漏 source_id")

    # 自动修复：对标记 verified 但缺作者或年份的来源降级为 unverified，
    # 避免整批因为单个数据质量问题失败。
    for item in sources:
        if item["verification_status"] == "verified":
            if not item.get("authors") or item.get("year") is None:
                item["verification_status"] = "unverified"
                note = "缺少作者或年份，从 verified 自动降级"
                if item.get("verification_note"):
                    item["verification_note"] = item["verification_note"] + "; " + note
                else:
                    item["verification_note"] = note

    # 降级后重新统计
    verified = [item for item in sources if item["verification_status"] == "verified"]
    required_usable = inputs["minimum_verified_sources"]
    required_direct = max(1, math.ceil(required_usable * 0.30))
    usable_verified = [item for item in verified if item.get("relevance_score", 0) >= 4]
    direct_verified = [item for item in verified if item.get("relevance_score", 0) >= 6]
    if not context.metadata.get("defer_minimum_verified_sources"):
        if len(usable_verified) < required_usable:
            issues.append(
                f"身份已核验且相关性不低于 4 的可用来源少于要求的 {required_usable} 条"
            )
        if len(direct_verified) < required_direct:
            issues.append(
                f"身份已核验且相关性不低于 6 的直接来源少于要求的 {required_direct} 条"
            )
    for item in verified:
        if candidates:
            candidate = candidates.get(item["source_id"])
            if candidate is None:
                issues.append(f"{item['source_id']} 不在检索候选中")
            elif any(item.get(field) != candidate.get(field) for field in ("title", "authors", "year", "doi", "arxiv_id", "url")):
                issues.append(f"{item['source_id']} 的核验元数据被模型修改")
        if not any([item.get("doi"), item.get("arxiv_id"), item.get("url")]):
            issues.append(f"{item['source_id']} 缺少稳定标识符，不能标记 verified")

    # 清理被降级来源的 citation_key
    verified_ids = {item["source_id"] for item in verified}
    output["citation_keys"] = {
        sid: key for sid, key in output.get("citation_keys", {}).items()
        if sid in verified_ids
    }

    # 同步更新统计数据
    output["verification_summary"] = {
        "verified_count": len(verified),
        "unverified_count": len(sources) - len(verified),
    }

    keys = list(output["citation_keys"].values())
    if len(keys) != len(set(keys)):
        issues.append("citation key 重复")
    return issues


def validate_evidence_traceability(inputs: dict[str, Any], output: dict[str, Any], context: RunContext) -> list[str]:
    issues: list[str] = []
    verified = {item["source_id"] for item in inputs["sources"] if item["verification_status"] == "verified"}
    relevance = {
        item["source_id"]: item.get("relevance_score", 0)
        for item in inputs["sources"]
        if item["verification_status"] == "verified"
    }
    claim_ids = [claim["claim_id"] for claim in output["claims"]]
    if len(claim_ids) != len(set(claim_ids)):
        issues.append("claim_id 重复")
    for claim in output["claims"]:
        referenced = set(claim["supporting_sources"]) | set(claim["contradicting_sources"])
        unknown = referenced - verified
        if unknown:
            issues.append(f"{claim['claim_id']} 引用了未核验来源: {', '.join(sorted(unknown))}")
        if claim["status"] == "usable" and not claim["supporting_sources"]:
            issues.append(f"{claim['claim_id']} 标记 usable 但没有支持来源")
        usable_support = [source_id for source_id in claim["supporting_sources"] if relevance.get(source_id, 0) >= 4]
        direct_support = [source_id for source_id in claim["supporting_sources"] if relevance.get(source_id, 0) >= 6]
        if claim["status"] == "usable" and claim["supporting_sources"] and not usable_support:
            issues.append(f"{claim['claim_id']} 没有相关性不低于 4 的可用支持来源")
        if claim["status"] == "usable" and claim["support_level"] == "strong" and not direct_support:
            issues.append(f"{claim['claim_id']} 标记 strong 但没有相关性不低于 6 的直接支持来源")
        if claim["claim_type"] == "literature" and claim["status"] == "usable" and claim["support_level"] == "none":
            issues.append(f"{claim['claim_id']} 文献论点不能在无支持时标记 usable")
    # 分批合成时，单个批次可能只贡献 material_gap/hypothesis 论点；这条“至少一个
    # usable claim”的全局门槛只在合并后的最终校验中强制执行。
    if not context.metadata.get("defer_min_usable_claims"):
        if not any(claim["status"] == "usable" for claim in output["claims"]):
            issues.append("证据综合没有产生任何 usable claim，必须补充相关来源或全文材料后再写作")
    known_claims = set(claim_ids)
    for gap in output.get("research_gaps", []):
        unknown = set(gap.get("related_claim_ids", [])) - known_claims
        if unknown:
            issues.append(f"研究缺口引用了未知 claim: {', '.join(sorted(unknown))}")
    return issues
