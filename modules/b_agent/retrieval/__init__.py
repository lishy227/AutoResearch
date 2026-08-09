"""真实学术检索适配器。"""

from pathlib import Path

from .aggregator import AcademicRetriever
from .cache import JsonFileCache
from .client import CachedJsonClient, RetrievalError
from .crossref import CrossrefVerifier
from .models import RetrievalConfig, RetrievalResult, SearchLog, SourceCandidate
from .openalex import OpenAlexProvider


def build_default_retriever(cache_dir: str | Path, config: RetrievalConfig | None = None) -> AcademicRetriever:
    config = config or RetrievalConfig()
    client = CachedJsonClient(config, JsonFileCache(cache_dir, config.cache_ttl_seconds))
    openalex = OpenAlexProvider(client, config)
    crossref = CrossrefVerifier(client, config) if config.verify_with_crossref else None
    return AcademicRetriever(openalex, crossref)


__all__ = ["AcademicRetriever", "RetrievalConfig", "RetrievalError", "RetrievalResult", "SearchLog", "SourceCandidate", "build_default_retriever"]
