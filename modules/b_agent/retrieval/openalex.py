"""OpenAlex Works API 适配器。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from .client import CachedJsonClient
from .models import RetrievalConfig, SearchLog, SourceCandidate


DOI_PREFIX = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = DOI_PREFIX.sub("", value.strip()).lower()
    return cleaned or None


def rebuild_abstract(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    positions = [(position, word) for word, values in index.items() for position in values]
    return " ".join(word for _, word in sorted(positions)) or None


class OpenAlexProvider:
    endpoint = "https://api.openalex.org/works"

    def __init__(self, client: CachedJsonClient, config: RetrievalConfig):
        self.client = client
        self.config = config

    async def search(self, query: str, limit: int, year_from: int | None, year_to: int | None) -> tuple[list[SourceCandidate], SearchLog]:
        filters = []
        if year_from:
            filters.append(f"from_publication_date:{year_from}-01-01")
        if year_to:
            filters.append(f"to_publication_date:{year_to}-12-31")
        params: dict[str, Any] = {"search": query, "per-page": min(max(limit, 1), 200)}
        if filters:
            params["filter"] = ",".join(filters)
        if self.config.openalex_api_key:
            params["api_key"] = self.config.openalex_api_key
        if self.config.crossref_mailto:
            params["mailto"] = self.config.crossref_mailto
        data = await self.client.get("openalex-search", self.endpoint, params, {"User-Agent": self.config.user_agent})
        candidates = [self._candidate(item) for item in data.get("results", []) if item.get("title")]
        searched_at = datetime.now(timezone.utc).isoformat()
        return candidates, SearchLog(
            query=query,
            service="OpenAlex",
            searched_at=searched_at,
            filters={"year_from": year_from, "year_to": year_to},
            result_count=len(candidates),
        )

    @staticmethod
    def _candidate(item: dict[str, Any]) -> SourceCandidate:
        authors = [
            authorship.get("author", {}).get("display_name")
            for authorship in item.get("authorships", [])
            if authorship.get("author", {}).get("display_name")
        ]
        ids = item.get("ids") or {}
        doi = normalize_doi(item.get("doi") or ids.get("doi"))
        primary = item.get("primary_location") or {}
        url = primary.get("landing_page_url") or primary.get("pdf_url") or ids.get("openalex")
        return SourceCandidate(
            title=item["title"].strip(), authors=authors, year=item.get("publication_year"),
            doi=doi, arxiv_id=None, url=url, abstract=rebuild_abstract(item.get("abstract_inverted_index")),
            source_provider="openalex", provider_id=item.get("id"),
        )
