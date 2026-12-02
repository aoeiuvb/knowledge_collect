"""多源免 Key 网页搜索（移植自 spider-pipeline/tools/web_search.py，异步化）。

Tavily / Parallel / Exa / Firecrawl / TinyFish 依次尝试，自动降级。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Awaitable, Callable

import httpx

from app.core.net import resolve_proxy
from app.core.runtime_settings import ProxySettings

DEFAULT_PROVIDERS = ["tavily", "parallel", "exa", "firecrawl", "tinyfish"]
_MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


@dataclass
class SearchItem:
    title: str
    url: str
    snippet: str
    published_date: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def parse_json_or_sse(raw: str) -> dict[str, Any]:
    stripped = raw.strip()
    if not stripped:
        raise ValueError("响应内容为空")
    if stripped[0] in "{[":
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    last: dict[str, Any] | None = None
    for line in stripped.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict):
            last = obj
            if "result" in obj or "error" in obj:
                return obj
    if last is not None:
        return last
    raise ValueError("无法解析 JSON/SSE 响应")


def _truncate(text: str, max_len: int = 500) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return cleaned if len(cleaned) <= max_len else cleaned[:max_len] + "…"


def _rpc_texts(rpc: dict[str, Any]) -> list[str]:
    if rpc.get("error"):
        raise RuntimeError(f"MCP 错误: {rpc['error']}")
    result = rpc.get("result")
    if not isinstance(result, dict):
        raise ValueError("无效的 JSON-RPC result")
    if result.get("isError"):
        raise RuntimeError(f"MCP 工具错误: {result.get('content')}")
    return [c["text"] for c in result.get("content", []) if isinstance(c, dict) and isinstance(c.get("text"), str)]


def normalize_items(data: Any, limit: int) -> list[SearchItem]:
    candidates: list[Any] = []
    if isinstance(data, list):
        candidates = data
    elif isinstance(data, dict):
        for key in ("results", "web", "organic", "items", "data"):
            val = data.get(key)
            if isinstance(val, list):
                candidates = val
                break
            if isinstance(val, dict):
                for sub in ("web", "results", "items"):
                    if isinstance(val.get(sub), list):
                        candidates = val[sub]
                        break
                if candidates:
                    break
    items: list[SearchItem] = []
    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or entry.get("link") or "").strip()
        if not url:
            continue
        snippet = entry.get("content") or entry.get("description") or entry.get("snippet") or entry.get("markdown") or ""
        if not snippet and isinstance(entry.get("excerpts"), list):
            snippet = " ".join(str(x) for x in entry["excerpts"] if x)
        pub = entry.get("published_date") or entry.get("publish_date") or entry.get("publishedDate") or entry.get("date") or ""
        items.append(SearchItem(str(entry.get("title") or url).strip(), url, _truncate(str(snippet)), str(pub).strip()))
        if len(items) >= limit:
            break
    return items


def parse_exa_blocks(texts: list[str], limit: int) -> list[SearchItem]:
    items: list[SearchItem] = []
    splitter = re.compile(r"(?=^Title:\s*)", re.M)
    for raw in texts:
        for chunk in (c.strip() for c in splitter.split(raw.strip()) if c.strip()):
            url_m = re.search(r"^URL:\s*(\S+)$", chunk, re.M)
            if url_m:
                title_m = re.search(r"^Title:\s*(.+)$", chunk, re.M)
                pub_m = re.search(r"^Published(?:\s+Date)?:\s*(.+)$", chunk, re.M)
                body_m = re.search(r"^(?:Highlights|Text|Summary):\s*(.+)$", chunk, re.M | re.S)
                items.append(
                    SearchItem(
                        (title_m.group(1) if title_m else url_m.group(1)).strip(),
                        url_m.group(1).strip(),
                        _truncate(body_m.group(1) if body_m else chunk),
                        pub_m.group(1).strip() if pub_m else "",
                    )
                )
            else:
                try:
                    items.extend(normalize_items(json.loads(chunk), limit))
                except ValueError:
                    pass
            if len(items) >= limit:
                return items[:limit]
    return items[:limit]


class SearchClient:
    def __init__(self, proxy: ProxySettings, providers: list[str] | None = None, timeout: float = 20.0) -> None:
        self.providers = providers or DEFAULT_PROVIDERS
        proxy_url = resolve_proxy(proxy, "https://api.tavily.com")
        self._client = httpx.AsyncClient(proxy=proxy_url, timeout=timeout, trust_env=False)
        self._dispatch: dict[str, Callable[[str, int], Awaitable[list[SearchItem]]]] = {
            "tavily": self._tavily,
            "parallel": self._parallel,
            "exa": self._exa,
            "firecrawl": self._firecrawl,
            "tinyfish": self._tinyfish,
        }

    async def search(self, query: str, max_results: int = 6) -> dict[str, Any]:
        query = (query or "").strip()
        if not query:
            return {"ok": False, "error": "query 不能为空", "results": []}
        limit = max(1, min(int(max_results or 6), 20))
        errors: list[str] = []
        for name in self.providers:
            handler = self._dispatch.get(name)
            if handler is None:
                continue
            try:
                items = await handler(query, limit)
                if items:
                    return {
                        "ok": True,
                        "provider": name,
                        "query": query,
                        "results": [i.to_dict() for i in items[:limit]],
                        "fallback_errors": errors,
                    }
                errors.append(f"{name}: 结果为空")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:200]}")
        return {"ok": False, "query": query, "error": "所有搜索源均未返回结果", "details": errors, "results": []}

    async def _mcp_call(self, url: str, tool: str, arguments: dict[str, Any], headers: dict[str, str] | None = None) -> list[str]:
        resp = await self._client.post(
            url,
            headers=headers or _MCP_HEADERS,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}},
        )
        resp.raise_for_status()
        return _rpc_texts(parse_json_or_sse(resp.text))

    async def _tavily(self, query: str, limit: int) -> list[SearchItem]:
        resp = await self._client.post(
            "https://api.tavily.com/search",
            headers={"Content-Type": "application/json", "X-Client-Name": "knowledge-collect", "X-Tavily-Access-Mode": "keyless"},
            json={"query": query, "search_depth": "basic", "max_results": limit},
        )
        resp.raise_for_status()
        return normalize_items(resp.json(), limit)

    async def _parallel(self, query: str, limit: int) -> list[SearchItem]:
        texts = await self._mcp_call(
            "https://search.parallel.ai/mcp", "web_search", {"objective": query, "search_queries": [query]}
        )
        items: list[SearchItem] = []
        for txt in texts:
            items.extend(normalize_items(json.loads(txt), limit))
        return items[:limit]

    async def _exa(self, query: str, limit: int) -> list[SearchItem]:
        texts = await self._mcp_call("https://mcp.exa.ai/mcp", "web_search_exa", {"query": query, "numResults": limit})
        return parse_exa_blocks(texts, limit)

    async def _firecrawl(self, query: str, limit: int) -> list[SearchItem]:
        texts = await self._mcp_call("https://mcp.firecrawl.dev/v2/mcp", "firecrawl_search", {"query": query, "limit": limit})
        items: list[SearchItem] = []
        for txt in texts:
            items.extend(normalize_items(json.loads(txt), limit))
        return items[:limit]

    async def _tinyfish(self, query: str, limit: int) -> list[SearchItem]:
        headers = dict(_MCP_HEADERS, **{"X-TinyFish-Access-Mode": "keyless"})
        init = await self._client.post(
            "https://agent.tinyfish.ai/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "knowledge-collect", "version": "1.0"}},
            },
        )
        init.raise_for_status()
        if init.headers.get("mcp-session-id"):
            headers["Mcp-Session-Id"] = init.headers["mcp-session-id"]
        texts = await self._mcp_call("https://agent.tinyfish.ai/mcp", "search", {"query": query}, headers)
        items: list[SearchItem] = []
        for txt in texts:
            try:
                items.extend(normalize_items(json.loads(txt.strip()), limit))
            except ValueError:
                items.extend(parse_exa_blocks([txt.strip()], limit))
        return items[:limit]

    async def close(self) -> None:
        await self._client.aclose()
