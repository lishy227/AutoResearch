"""模型检索计划的确定性执行器。"""

from __future__ import annotations

import asyncio

from .crossref import CrossrefVerifier
from .models import RetrievalResult, SourceCandidate
from .openalex import OpenAlexProvider, normalize_doi


class AcademicRetriever:
    def __init__(self, openalex: OpenAlexProvider, crossref: CrossrefVerifier | None = None):
        self.openalex = openalex
        self.crossref = crossref

    async def verify_candidates(self, candidates: list[dict]) -> list[SourceCandidate]:
        """Verify user-supplied bibliography records without running discovery."""
        records = [
            SourceCandidate(
                **{
                    key: value for key, value in item.items()
                    if key in SourceCandidate.model_fields and key != "source_provider"
                },
                source_provider=item.get("source_provider") or "user-provided",
            )
            for item in candidates
        ]
        if self.crossref:
            records = list(await asyncio.gather(*(self.crossref.verify(item) for item in records)))
        return records

    async def retrieve(self, plan: dict, minimum_sources: int, year_from: int | None = None, year_to: int | None = None) -> RetrievalResult:
        ranked_lists: list[list[SourceCandidate]] = []
        logs = []
        failures: list[dict[str, str]] = []
        queries = plan.get("queries") or []
        # OpenAlex records can contain large inverted abstracts.  Keeping each
        # page small is much more reliable on slow or unstable connections;
        # multiple planned queries still provide breadth and deduplication.
        per_query = min(
            self.openalex.config.openalex_per_query_limit,
            max(minimum_sources, 20),
        )
        for item in queries:
            query = item["query"] if isinstance(item, dict) else str(item)
            try:
                found, log = await self.openalex.search(query, per_query, year_from, year_to)
                ranked_lists.append(found)
                logs.append(log)
            except Exception as exc:
                detail = str(exc).strip() or repr(exc)
                failures.append({"query": query, "reason": f"{type(exc).__name__}: {detail}"})
        # Reciprocal Rank Fusion preserves each query's OpenAlex relevance
        # ordering while rewarding papers retrieved by multiple independent
        # query formulations. This avoids first-query candidates occupying the
        # complete verification budget.
        fused: dict[str, dict] = {}
        for ranked in ranked_lists:
            seen_in_query: set[str] = set()
            for rank, candidate in enumerate(ranked, 1):
                key = normalize_doi(candidate.doi) or candidate.provider_id or candidate.title.casefold()
                if key in seen_in_query:
                    continue
                seen_in_query.add(key)
                entry = fused.setdefault(
                    key,
                    {"candidate": candidate, "score": 0.0, "queries": 0, "best_rank": rank},
                )
                entry["score"] += 1.0 / (60 + rank)
                entry["queries"] += 1
                entry["best_rank"] = min(entry["best_rank"], rank)
        ordered = sorted(
            fused.values(),
            key=lambda item: (-item["score"], -item["queries"], item["best_rank"], item["candidate"].title.casefold()),
        )
        unique: list[SourceCandidate] = []
        for item in ordered:
            candidate = item["candidate"]
            candidate.matched_query_count = item["queries"]
            candidate.retrieval_fusion_score = item["score"]
            unique.append(candidate)
        selected = unique[: max(minimum_sources * 3, minimum_sources)]
        if self.crossref:
            # 并发核验：网络往返重叠，派发仍受 min_interval 与并发上限约束。
            selected = list(await asyncio.gather(*(self.crossref.verify(item) for item in selected)))
        usable = [item for item in selected if item.doi or item.arxiv_id or item.url]
        for index, item in enumerate(usable, 1):
            item.source_id = f"SRC-{index:03d}"
        return RetrievalResult(search_log=logs, candidates=usable, failures=failures)
