"""Server-owned LLM and retrieval dependencies for B Agent.

Credentials are read only from the server environment.  Client-supplied API
keys are deliberately unsupported in the current release.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import httpx

from modules.b_agent.providers import FunctionProvider, LLMCall, LLMResponse, ToolCall, Usage
from modules.b_agent.retrieval import RetrievalConfig, build_default_retriever


class BProviderConfigurationError(RuntimeError):
    pass


def _describe_provider_error(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        body = exc.response.text[:1000].replace("\n", " ")
        return f"{type(exc).__name__}: HTTP {exc.response.status_code}; body={body}"
    message = str(exc)
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _settings() -> dict[str, Any]:
    return {
        "api_key": os.getenv("LLM_API_KEY", "").strip(),
        "base_url": os.getenv("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/"),
        "model": os.getenv("LLM_MODEL", "deepseek-chat"),
        "timeout": float(os.getenv("LLM_TIMEOUT_SECONDS", "240")),
        "attempts": int(os.getenv("LLM_MAX_ATTEMPTS", "4")),
        # 输出 token 上限。不显式下发时 DeepSeek 默认仅 ~4096，长输出会被静默
        # 截断成非法 JSON；显式抬到模型允许的最大值以留足头顶空间。
        "max_output_tokens": int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "8192")),
    }


def provider_status() -> dict[str, Any]:
    cfg = _settings()
    return {
        "configured": bool(cfg["api_key"]),
        "provider": "openai-compatible",
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "credential_source": "server_environment",
    }


def build_server_provider() -> FunctionProvider:
    cfg = _settings()
    if not cfg["api_key"]:
        raise BProviderConfigurationError("服务端未配置 LLM_API_KEY")

    async def call(request: LLMCall) -> LLMResponse:
        messages: list[dict[str, Any]] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.extend(dict(item) for item in request.messages)
        payload: dict[str, Any] = {
            "model": request.model or cfg["model"],
            "messages": messages,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        max_tokens = request.max_output_tokens or cfg["max_output_tokens"]
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if request.output_schema and not request.tools:
            if "api.deepseek.com" in cfg["base_url"].lower():
                messages.append({
                    "role": "system",
                    "content": "Return only one JSON object matching this JSON Schema exactly:\n"
                    + json.dumps(request.output_schema, ensure_ascii=False),
                })
                payload["response_format"] = {"type": "json_object"}
            else:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "b_agent_output", "strict": True, "schema": request.output_schema},
                }
        if request.tools:
            payload["tools"] = [{
                "type": "function",
                "function": {"name": item.name, "description": item.description, "parameters": item.input_schema},
            } for item in request.tools]

        headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
        timeout = httpx.Timeout(cfg["timeout"], connect=30, read=cfg["timeout"], write=60, pool=30)
        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(1, cfg["attempts"] + 1):
                try:
                    response = await client.post(f"{cfg['base_url']}/chat/completions", headers=headers, json=payload)
                    response.raise_for_status()
                    data = response.json()
                    choice = data["choices"][0]
                    message = choice.get("message", {})
                    content = message.get("content", "")
                    if isinstance(content, list):
                        content = "".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
                    raw_tool_calls = message.get("tool_calls") or []
                    tool_calls: list[ToolCall] = []
                    for tc in raw_tool_calls:
                        try:
                            args = json.loads(tc["function"]["arguments"])
                        except (json.JSONDecodeError, KeyError):
                            args = {}
                        tool_calls.append(ToolCall(
                            id=tc.get("id"),
                            name=tc["function"]["name"],
                            arguments=args,
                        ))
                    usage = data.get("usage") or {}
                    return LLMResponse(
                        text=str(content or ""), model=data.get("model") or payload["model"],
                        provider="server-openai-compatible",
                        tool_calls=tuple(tool_calls),
                        usage=Usage(input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0)),
                        finish_reason=choice.get("finish_reason") or "unknown", request_id=data.get("id"),
                    )
                except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                    last_error = exc
                    if attempt == cfg["attempts"]:
                        break
                    await asyncio.sleep(min(2 ** (attempt - 1), 10))
        detail = _describe_provider_error(last_error) if last_error is not None else "unknown error"
        raise RuntimeError(f"模型服务调用失败: {detail}")

    return FunctionProvider(call, name="server-openai-compatible", default_model=cfg["model"])


def build_server_retriever(project_dir):
    config = RetrievalConfig(
        openalex_api_key=os.getenv("OPENALEX_API_KEY") or None,
        crossref_mailto=os.getenv("CROSSREF_MAILTO") or None,
        timeout_seconds=float(os.getenv("B_RETRIEVAL_TIMEOUT_SECONDS", "90")),
        max_attempts=int(os.getenv("B_RETRIEVAL_MAX_ATTEMPTS", "5")),
        crossref_max_concurrency=int(os.getenv("B_CROSSREF_MAX_CONCURRENCY", "8")),
    )
    return build_default_retriever(project_dir / "B" / "retrieval_cache", config)
