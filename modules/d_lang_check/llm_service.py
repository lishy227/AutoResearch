"""
llm_service.py — Unified LLM client for DeepSeek API.

All D module capabilities use this single module for LLM calls.
Configure via DEEPSEEK_API_KEY environment variable.

Usage:
    from modules.d_lang_check.llm_service import call_llm, parse_json_response
    raw = call_llm(system_prompt, user_message, json_mode=True)
    data = parse_json_response(raw)
"""

from __future__ import annotations

import json
import os
import re
import logging
import time

from dotenv import load_dotenv

logger = logging.getLogger("autoresearch.d_lang_check.llm")

# 加载项目根目录 .env（幂等，进程内只生效一次）
load_dotenv()


class LLMServiceError(Exception):
    """LLM service error."""
    def __init__(self, message: str, code: str = "LLM_ERROR", status: int = 500):
        super().__init__(message)
        self.code = code
        self.status = status


def _get_api_key() -> str:
    """读取 API key：优先项目统一 LLM_API_KEY，兼容 DEEPSEEK_API_KEY。"""
    return os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY", "")


def _get_base_url() -> str:
    """读取 API base：优先 LLM_BASE_URL，默认 DeepSeek 官方地址。"""
    return (os.environ.get("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")


def _get_model() -> str:
    """读取模型名：优先 LLM_MODEL，兼容 BACKUP_LLM_MODEL，默认 deepseek-chat。"""
    return (
        os.environ.get("LLM_MODEL")
        or os.environ.get("BACKUP_LLM_MODEL")
        or "deepseek-chat"
    )


def call_llm(
    system_prompt: str,
    user_message: str,
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int = 4096,
    json_mode: bool = False,
    max_retries: int = 3,
    timeout: int = 120,
) -> str:
    """Call DeepSeek LLM API with retry and JSON fault-tolerance.

    Args:
        system_prompt: System-level instruction (persona + constraints)
        user_message:  User prompt with input text
        model:         Model override (default: deepseek-v4-pro)
        temperature:   Sampling temperature (0.0-1.0)
        max_tokens:    Max output tokens
        json_mode:     If True, enable JSON response format
        max_retries:   Retry count with exponential backoff
        timeout:       Request timeout in seconds

    Returns:
        Raw LLM response text

    Raises:
        LLMServiceError: On missing API key or API failure after all retries
    """
    if not _get_api_key():
        raise LLMServiceError(
            "LLM_API_KEY (or DEEPSEEK_API_KEY) environment variable not set. "
            "Set it in .env to use the D module LLM capabilities.",
            code="NO_API_KEY", status=401,
        )

    model = model or _get_model()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]
    if json_mode:
        # DeepSeek 要求：启用 json_object 时 prompt 中必须出现 'json' 字样，
        # 否则返回 400 invalid_request_error。代码层兑底，不依赖提示词措辞。
        if "json" not in (system_prompt + user_message).lower():
            messages.append({
                "role": "system",
                "content": (
                    "Respond with valid JSON only (no markdown fences, no extra text). "
                    "Follow the exact JSON structure requested in the output format section."
                ),
            })

    for attempt in range(max_retries):
        try:
            return _call_deepseek(messages, model, temperature, max_tokens, json_mode, timeout)
        except Exception as e:
            logger.warning("LLM call attempt %d/%d failed: %s", attempt + 1, max_retries, e)
            if attempt == max_retries - 1:
                raise LLMServiceError(
                    f"DeepSeek API call failed after {max_retries} retries: {e}",
                    code="API_ERROR", status=502,
                )
            time.sleep(2 ** attempt)


def parse_json_response(raw: str) -> dict | list:
    """Fault-tolerant JSON parsing for LLM responses.

    Handles: markdown code fences, trailing commas, truncated JSON,
    and JSON wrapped in explanatory text.
    """
    raw = raw.strip()

    # Strip markdown fences
    if raw.startswith("```"):
        raw = re.sub(r"^```\w*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

    # Try direct parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Fix trailing commas
    fixed = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(fixed)
    except json.JSONDecodeError:
        pass

    # Try to extract JSON array or object from mixed text
    for start_char, end_char in [("[", "]"), ("{", "}")]:
        idx_s = raw.find(start_char)
        idx_e = raw.rfind(end_char)
        if idx_s >= 0 and idx_e > idx_s:
            try:
                return json.loads(raw[idx_s:idx_e + 1])
            except json.JSONDecodeError:
                continue

    raise ValueError(f"Failed to parse LLM JSON response: {raw[:200]}...")


def _call_deepseek(
    messages: list[dict],
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
    timeout: int,
) -> str:
    """Call DeepSeek Chat Completions API (OpenAI-compatible)."""
    import httpx

    headers = {
        "Authorization": f"Bearer {_get_api_key()}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    response = httpx.post(
        f"{_get_base_url()}/chat/completions",
        json=payload,
        headers=headers,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"]
