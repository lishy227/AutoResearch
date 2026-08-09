"""Crossref DOI 元数据核验器。"""

from __future__ import annotations

import asyncio
import time
from urllib.parse import quote

from .client import CachedJsonClient, RetrievalError
from .models import RetrievalConfig, SourceCandidate
from .openalex import normalize_doi


class CrossrefVerifier:
    endpoint = "https://api.crossref.org/works"

    def __init__(self, client: CachedJsonClient, config: RetrievalConfig):
        self.client = client
        self.config = config
        # 只保护"派发时隙"的计算；睡眠与网络请求都在锁外进行，因此多个核验的
        # 网络往返可以重叠。语义仍是：相邻请求的派发至少间隔 min_interval。
        self._lock = asyncio.Lock()
        self._next_dispatch_at = 0.0
        self._semaphore = asyncio.Semaphore(config.crossref_max_concurrency)

    async def _reserve_slot(self) -> None:
        """预约一个按 min_interval 递增的派发时刻，然后在锁外等待到该时刻。"""
        async with self._lock:
            start = max(time.monotonic(), self._next_dispatch_at)
            self._next_dispatch_at = start + self.config.crossref_min_interval_seconds
        delay = start - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)

    async def verify(self, candidate: SourceCandidate) -> SourceCandidate:
        doi = normalize_doi(candidate.doi)
        if not doi:
            return candidate
        params = {"mailto": self.config.crossref_mailto} if self.config.crossref_mailto else {}
        try:
            async with self._semaphore:
                await self._reserve_slot()
                data = await self.client.get(
                    "crossref-work", f"{self.endpoint}/{quote(doi, safe='')}", params,
                    {"User-Agent": self.config.user_agent},
                )
        except RetrievalError:
            return candidate
        record = data.get("message") or {}
        titles = record.get("title") or []
        crossref_title = titles[0].strip() if titles else ""
        if crossref_title and self._comparable(crossref_title) != self._comparable(candidate.title):
            return candidate
        authors = [
            " ".join(filter(None, (item.get("given"), item.get("family"))))
            for item in record.get("author", [])
        ]
        dates = (record.get("published-print") or record.get("published-online") or record.get("issued") or {}).get("date-parts") or []
        year = dates[0][0] if dates and dates[0] else candidate.year
        candidate.title = crossref_title or candidate.title
        candidate.authors = [item for item in authors if item] or candidate.authors
        candidate.year = year
        candidate.doi = normalize_doi(record.get("DOI")) or doi
        candidate.url = record.get("URL") or candidate.url
        candidate.crossref_verified = True
        return candidate

    @staticmethod
    def _comparable(value: str) -> str:
        return "".join(character.lower() for character in value if character.isalnum())
