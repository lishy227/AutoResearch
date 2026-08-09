"""学术检索层的模型与配置。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RetrievalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    openalex_api_key: str | None = None
    crossref_mailto: str | None = None
    user_agent: str = "AutoResearch/1.0 (academic retrieval)"
    timeout_seconds: float = Field(default=30.0, gt=0)
    max_attempts: int = Field(default=3, ge=1, le=6)
    openalex_per_query_limit: int = Field(default=25, ge=5, le=200)
    cache_ttl_seconds: int = Field(default=604800, ge=0)
    verify_with_crossref: bool = True
    crossref_min_interval_seconds: float = Field(default=0.22, ge=0)
    # 429/5xx 退避等待的封顶秒数。学术 API 触发日配额时会返回超大的
    # Retry-After（OpenAlex 可达 ~12 小时）；超过此上限直接快速失败并给出可读
    # 原因，而不是让整个 run 静默挂起数小时。
    retry_backoff_cap_seconds: float = Field(default=30.0, gt=0)
    # 并发核验的在途请求上限。请求按 crossref_min_interval_seconds 间隔"派发"，
    # 但网络往返可以重叠，从而把逐个串行的 Crossref 核验大幅提速。
    crossref_max_concurrency: int = Field(default=8, ge=1, le=32)


class SourceCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = ""
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None
    abstract: str | None = None
    verification_status: str = "candidate"
    source_provider: str
    provider_id: str | None = None
    retrieved_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    crossref_verified: bool = False
    matched_query_count: int = Field(default=1, ge=1)
    retrieval_fusion_score: float = Field(default=0.0, ge=0)

    def public_dict(self) -> dict[str, Any]:
        """转换为 search-literature 既有输出契约。"""
        return self.model_dump(
            include={
                "source_id", "title", "authors", "year", "doi", "arxiv_id",
                "url", "abstract", "verification_status",
            }
        )


class SearchLog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    service: str
    searched_at: str
    filters: dict[str, Any] = Field(default_factory=dict)
    result_count: int = Field(ge=0)


class RetrievalResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_log: list[SearchLog]
    candidates: list[SourceCandidate]
    failures: list[dict[str, str]] = Field(default_factory=list)

    def skill_output(self) -> dict[str, Any]:
        return {
            "search_log": [item.model_dump(mode="json") for item in self.search_log],
            "candidates": [item.public_dict() for item in self.candidates],
            "failures": self.failures,
        }
