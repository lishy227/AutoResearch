"""带重试和缓存的只读 HTTP JSON 客户端。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .cache import JsonFileCache
from .models import RetrievalConfig


class RetrievalError(RuntimeError):
    pass


def _parse_retry_after(value: str | None) -> float | None:
    """解析 Retry-After 头（仅支持秒数形式；HTTP-date 或非法值返回 None）。"""
    if not value:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


class CachedJsonClient:
    def __init__(self, config: RetrievalConfig, cache: JsonFileCache, client: httpx.AsyncClient | None = None):
        self.config = config
        self.cache = cache
        self._client = client

    async def get(self, namespace: str, url: str, params: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        key = self.cache.key(namespace, {"url": url, **params})
        cached = self.cache.get(key)
        if isinstance(cached, dict):
            return cached
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self.config.timeout_seconds)
        try:
            for attempt in range(self.config.max_attempts):
                try:
                    response = await client.get(url, params=params, headers=headers)
                    if response.status_code == 429 or response.status_code >= 500:
                        cap = self.config.retry_backoff_cap_seconds
                        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                        # 日配额耗尽时 Retry-After 可能是数小时——绝不静默长睡，
                        # 直接以可读原因快速失败，让上层记录并停止。
                        if retry_after is not None and retry_after > cap:
                            raise RetrievalError(
                                f"{namespace} 被限流 (HTTP {response.status_code})，"
                                f"Retry-After={int(retry_after)}s 超过上限 {int(cap)}s；"
                                f"很可能是学术 API 日配额耗尽，请配置 API key 或稍后重试"
                            )
                        if attempt + 1 < self.config.max_attempts:
                            delay = retry_after if retry_after is not None else 0.5 * (2**attempt)
                            await asyncio.sleep(min(delay, cap))
                            continue
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict):
                        raise RetrievalError(f"{namespace} 返回的不是 JSON 对象")
                    self.cache.put(key, payload)
                    return payload
                except (httpx.HTTPError, ValueError) as exc:
                    if attempt + 1 >= self.config.max_attempts:
                        detail = str(exc).strip() or repr(exc)
                        raise RetrievalError(f"{namespace} 请求失败 ({type(exc).__name__}): {detail}") from exc
                    await asyncio.sleep(0.5 * (2**attempt))
        finally:
            if owns_client:
                await client.aclose()
        raise RetrievalError(f"{namespace} 请求失败")
