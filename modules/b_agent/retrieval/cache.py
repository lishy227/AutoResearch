"""简单的文件缓存，避免重复占用公共学术 API。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


class JsonFileCache:
    def __init__(self, root: str | Path, ttl_seconds: int):
        self.root = Path(root)
        self.ttl_seconds = ttl_seconds

    @staticmethod
    def key(namespace: str, params: dict[str, Any]) -> str:
        value = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return f"{namespace}-{hashlib.sha256(value.encode('utf-8')).hexdigest()}"

    def get(self, key: str) -> Any | None:
        path = self.root / f"{key}.json"
        if not path.exists() or self.ttl_seconds == 0:
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if time.time() - payload.get("cached_at", 0) > self.ttl_seconds:
            return None
        return payload.get("value")

    def put(self, key: str, value: Any) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{key}.json"
        fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump({"cached_at": time.time(), "value": value}, stream, ensure_ascii=False)
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
