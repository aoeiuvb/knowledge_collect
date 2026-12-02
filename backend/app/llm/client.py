"""OpenAI Chat Completions 协议异步客户端（移植自 spider-pipeline/llm.py）。

- 单次请求总重试预算；429/502/503/504 与网络异常自动重试并退避
- 网关不支持 reasoning_effort 时自动去除
- 本地地址免代理
- complete_json：要求 JSON 输出，解析失败自动请求修复一次
- stream：流式输出内容增量
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable
from urllib.parse import urlparse

import httpx

from app.core.runtime_settings import LLMSettings

_RETRYABLE_STATUS = (429, 500, 502, 503, 504)
_MIN_ATTEMPT_SECONDS = 20.0

RetryCallback = Callable[[dict[str, Any]], None]


class LLMError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ChatResult:
    message: dict[str, Any]
    finish_reason: str | None
    usage: dict[str, Any] = field(default_factory=dict)

    @property
    def content(self) -> str:
        return self.message.get("content") or ""

    @property
    def total_tokens(self) -> int:
        u = self.usage or {}
        if u.get("total_tokens") is not None:
            return int(u["total_tokens"])
        return int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)


def _completions_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/chat/completions") else trimmed + "/chat/completions"


def _is_local(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def extract_json(text: str) -> Any:
    """从模型输出中提取 JSON（兼容 ```json 代码块与前后说明文字）。"""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start, end = text.find(open_ch), text.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except ValueError:
                continue
    raise ValueError("模型输出不是合法 JSON")


class LLMClient:
    def __init__(self, settings: LLMSettings, on_retry: RetryCallback | None = None) -> None:
        self.settings = settings
        self.endpoint = _completions_url(settings.base_url)
        self.on_retry = on_retry
        self._drop_reasoning = False
        self._client = httpx.AsyncClient(trust_env=not _is_local(settings.base_url), timeout=None)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = "Bearer " + self.settings.api_key
        return headers

    def _payload(
        self, messages: list[dict[str, Any]], model: str, tools: list[dict[str, Any]] | None, **extra: Any
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": messages}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if self.settings.max_tokens:
            payload["max_tokens"] = self.settings.max_tokens
        if self.settings.temperature is not None:
            payload["temperature"] = self.settings.temperature
        if self.settings.reasoning_effort and not self._drop_reasoning:
            payload["reasoning_effort"] = self.settings.reasoning_effort
        payload.update(extra)
        return payload

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> ChatResult:
        payload = self._payload(messages, model, tools)
        budget = float(self.settings.retry_budget_seconds or 0)
        timeout = float(self.settings.timeout_seconds)
        started = time.monotonic()
        deadline = started + budget if budget > 0 else None
        max_attempts = max(3, min(50, int(budget / max(timeout, 1)) + 2)) if budget > 0 else 3
        attempt = 0
        last_error: Exception | None = None

        while attempt < max_attempts:
            attempt_timeout = timeout
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if attempt > 0 and remaining < min(_MIN_ATTEMPT_SECONDS, budget / 4):
                    break
                attempt_timeout = max(1.0, min(timeout, remaining))
            attempt += 1
            try:
                resp = await self._client.post(
                    self.endpoint, headers=self._headers(), json=payload, timeout=attempt_timeout
                )
                if resp.status_code == 400 and "reasoning_effort" in payload and "reasoning_effort" in resp.text:
                    self._drop_reasoning = True
                    payload.pop("reasoning_effort", None)
                    attempt -= 1
                    continue
                if resp.status_code in _RETRYABLE_STATUS:
                    last_error = LLMError("http_error", f"LLM 接口 HTTP {resp.status_code}: {resp.text[:400]}")
                    await self._backoff(attempt, started, last_error)
                    continue
                if resp.status_code >= 400:
                    raise LLMError("http_error", f"LLM 接口 HTTP {resp.status_code}: {resp.text[:600]}")
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError("empty_response", f"LLM 响应缺少 choices: {str(data)[:300]}")
                choice = choices[0]
                return ChatResult(
                    message=choice.get("message") or {},
                    finish_reason=choice.get("finish_reason"),
                    usage=data.get("usage") or {},
                )
            except httpx.HTTPError as exc:
                last_error = exc
                await self._backoff(attempt, started, exc)
        raise LLMError("retry_exhausted", f"LLM 重试耗尽（{attempt} 次）：{last_error}")

    async def _backoff(self, attempt: int, started: float, reason: Exception) -> None:
        if self.on_retry:
            self.on_retry(
                {"attempt": attempt, "elapsed_seconds": time.monotonic() - started, "reason": str(reason)[:300]}
            )
        await asyncio.sleep(min(2.0 * attempt, 8.0))

    async def chat(self, system: str, user: str, *, model: str) -> ChatResult:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        result = await self.complete(messages, model=model)
        if result.finish_reason == "length" and not result.content:
            raise LLMError("truncated", "模型输出达到长度上限")
        if not result.content.strip():
            raise LLMError("empty_response", "模型未返回内容")
        return result

    async def complete_json(self, system: str, user: str, *, model: str) -> tuple[Any, int]:
        """返回 (解析后的 JSON, 消耗 token)。"""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        result = await self.complete(messages, model=model)
        tokens = result.total_tokens
        try:
            return extract_json(result.content), tokens
        except ValueError:
            messages += [
                {"role": "assistant", "content": result.content},
                {"role": "user", "content": "上面的输出不是合法 JSON。请只输出符合要求的 JSON，不要任何额外文字。"},
            ]
            retry = await self.complete(messages, model=model)
            return extract_json(retry.content), tokens + retry.total_tokens

    async def stream(self, messages: list[dict[str, Any]], *, model: str) -> AsyncIterator[str]:
        payload = self._payload(messages, model, None, stream=True)
        async with self._client.stream(
            "POST", self.endpoint, headers=self._headers(), json=payload, timeout=self.settings.timeout_seconds
        ) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                if resp.status_code == 400 and b"reasoning_effort" in body and "reasoning_effort" in payload:
                    self._drop_reasoning = True
                    async for chunk in self.stream(messages, model=model):
                        yield chunk
                    return
                raise LLMError("http_error", f"LLM 接口 HTTP {resp.status_code}: {body[:400]!r}")
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                for choice in obj.get("choices") or []:
                    delta = (choice.get("delta") or {}).get("content")
                    if delta:
                        yield delta

    async def list_models(self) -> list[str]:
        url = self.settings.base_url.rstrip("/") + "/models"
        resp = await self._client.get(url, headers=self._headers(), timeout=15)
        resp.raise_for_status()
        return [m.get("id") for m in resp.json().get("data", []) if m.get("id")]

    async def close(self) -> None:
        await self._client.aclose()
