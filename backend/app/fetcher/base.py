"""抓取层协议与数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from app.core.net import ProxyMode

Engine = Literal["http", "browser"]
FetchMode = Literal["auto", "http", "browser"]


class FetchError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    content_type: str
    body: bytes
    text: str
    engine: Engine
    headers: dict[str, str] = field(default_factory=dict)
    elapsed_ms: int = 0


@dataclass
class Asset:
    url: str
    content: bytes
    content_type: str


class Fetcher(Protocol):
    async def fetch(
        self,
        url: str,
        *,
        mode: FetchMode = "auto",
        proxy_mode: ProxyMode = "auto",
        referer: str | None = None,
        on_event: Any = None,
        allow_manual_verify: bool = False,
        retain_challenge: bool = False,
        run_id: int | None = None,
    ) -> FetchResult: ...

    async def fetch_asset(
        self, url: str, *, referer: str | None = None, proxy_mode: ProxyMode = "auto"
    ) -> Asset: ...

    async def close(self) -> None: ...


class DomainProfileStore(Protocol):
    """域名画像存储（由 DB 层实现并注入，抓取层不依赖数据库）。"""

    async def preferred_engine(self, domain: str) -> Engine: ...

    async def prefer_direct(self, domain: str) -> bool: ...

    async def mark_browser(self, domain: str, reason: str) -> None: ...

    async def mark_direct(self, domain: str, reason: str) -> None: ...

    async def record_success(self, domain: str, engine: Engine) -> None: ...


class MemoryDomainProfileStore:
    """内存实现，用于测试或无数据库场景。"""

    def __init__(self) -> None:
        self.engines: dict[str, Engine] = {}
        self.direct: set[str] = set()
        self.streak: dict[str, int] = {}

    async def preferred_engine(self, domain: str) -> Engine:
        return self.engines.get(domain, "http")

    async def prefer_direct(self, domain: str) -> bool:
        return domain in self.direct

    async def mark_browser(self, domain: str, reason: str) -> None:
        self.engines[domain] = "browser"
        self.streak[domain] = 0

    async def mark_direct(self, domain: str, reason: str) -> None:
        self.direct.add(domain)

    async def record_success(self, domain: str, engine: Engine) -> None:
        self.streak[domain] = self.streak.get(domain, 0) + 1


def domain_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()
