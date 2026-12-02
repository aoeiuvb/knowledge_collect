"""HTTP 抓取：curl_cffi 模拟 Chrome 真实指纹（TLS JA3/JA4、HTTP/2 帧、头部顺序）。

只补充与当前 Chrome 版本自洽的头（Accept-Language / Referer / Sec-Fetch-*），
不覆写 User-Agent 与 sec-ch-ua，避免与 TLS 指纹矛盾；
同时逐跳校验重定向目标，防止 302 跳转到本机/私网触发 SSRF。
"""

from __future__ import annotations

import time
from email.message import Message
from typing import Callable
from urllib.parse import urljoin, urlsplit

from bs4 import UnicodeDammit
from curl_cffi import requests as curl_requests
from curl_cffi.requests import AsyncSession

from app.core.net import ProxyMode, SSRFBlockedError, async_validate_public_url, resolve_proxy
from app.core.runtime_settings import FetchSettings, ProxySettings
from app.fetcher.base import Asset, FetchError, FetchResult

MAX_BODY_BYTES = 20 * 1024 * 1024
MAX_ASSET_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 10
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
IMPERSONATE = "chrome"

ACCEPT_IMAGE = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"


def decode_body(body: bytes, content_type: str) -> str:
    msg = Message()
    msg["Content-Type"] = content_type or ""
    charset = msg.get_content_charset()
    if charset:
        try:
            return body.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass
    dammit = UnicodeDammit(body, is_html="html" in (content_type or "").lower() or not content_type)
    if dammit.unicode_markup is not None:
        return dammit.unicode_markup
    return body.decode("utf-8", "replace")


def _sec_fetch_site(url: str, referer: str | None) -> str:
    if not referer:
        return "none"
    a, b = urlsplit(url), urlsplit(referer)
    if (a.scheme, a.netloc) == (b.scheme, b.netloc):
        return "same-origin"
    da = ".".join((a.hostname or "").split(".")[-2:])
    db = ".".join((b.hostname or "").split(".")[-2:])
    return "same-site" if da == db else "cross-site"


class HttpFetcher:
    def __init__(self, fetch_settings: FetchSettings, proxy_settings: ProxySettings) -> None:
        self.fetch_settings = fetch_settings
        self.proxy_settings = proxy_settings
        self._session: AsyncSession | None = None

    def _get_session(self) -> AsyncSession:
        if self._session is None:
            # 禁止隐式读取环境代理变量，代理完全由 resolve_proxy 控制（直连时真正不走代理）
            self._session = AsyncSession(impersonate=IMPERSONATE, trust_env=False)
        return self._session

    def resolve(self, url: str, proxy_mode: ProxyMode = "auto") -> str | None:
        return resolve_proxy(self.proxy_settings, url, proxy_mode)

    def _nav_headers(self, url: str, referer: str | None) -> dict[str, str]:
        headers = {
            "sec-fetch-site": _sec_fetch_site(url, referer),
            "accept-language": self.fetch_settings.accept_language,
        }
        if referer:
            headers["referer"] = referer
        return headers

    async def _get_with_safe_redirects(
        self,
        url: str,
        *,
        headers_fn: Callable[[str], dict[str, str]],
        proxy_mode: ProxyMode,
        timeout: float,
    ):
        session = self._get_session()
        current_url = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                await async_validate_public_url(
                    current_url, allow_private=self.fetch_settings.allow_private_hosts
                )
            except SSRFBlockedError as exc:
                raise FetchError("ssrf_blocked", str(exc)) from exc
            try:
                resp = await session.get(
                    current_url,
                    headers=headers_fn(current_url),
                    proxy=self.resolve(current_url, proxy_mode),
                    timeout=timeout,
                    allow_redirects=False,
                    impersonate=IMPERSONATE,
                )
            except curl_requests.errors.RequestsError as exc:
                raise FetchError("network_error", f"HTTP 请求失败：{exc}") from exc

            location = resp.headers.get("location") if resp.status_code in _REDIRECT_STATUSES else None
            if location:
                current_url = urljoin(current_url, location.strip())
                continue
            return resp, current_url

        raise FetchError("network_error", f"HTTP 重定向次数超过上限（{MAX_REDIRECTS}）")

    async def fetch(
        self,
        url: str,
        *,
        referer: str | None = None,
        proxy_mode: ProxyMode = "auto",
        timeout_seconds: float | None = None,
    ) -> FetchResult:
        started = time.monotonic()
        resp, final_url = await self._get_with_safe_redirects(
            url,
            headers_fn=lambda u: self._nav_headers(u, referer),
            proxy_mode=proxy_mode,
            timeout=timeout_seconds or self.fetch_settings.timeout_seconds,
        )
        body = resp.content or b""
        if len(body) > MAX_BODY_BYTES:
            raise FetchError("too_large", "响应超过 20 MiB")
        content_type = resp.headers.get("content-type", "")
        return FetchResult(
            url=url,
            final_url=str(resp.url) or final_url,
            status=resp.status_code,
            content_type=content_type,
            body=body,
            text=decode_body(body, content_type),
            engine="http",
            headers={k.lower(): v for k, v in resp.headers.items()},
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    async def fetch_asset(
        self, url: str, *, referer: str | None = None, proxy_mode: ProxyMode = "auto"
    ) -> Asset:
        def _asset_headers(u: str) -> dict[str, str]:
            headers = {
                "accept": ACCEPT_IMAGE,
                "sec-fetch-site": _sec_fetch_site(u, referer),
                "sec-fetch-mode": "no-cors",
                "sec-fetch-dest": "image",
                "accept-language": self.fetch_settings.accept_language,
            }
            if referer:
                headers["referer"] = referer
            return headers

        resp, _ = await self._get_with_safe_redirects(
            url,
            headers_fn=_asset_headers,
            proxy_mode=proxy_mode,
            timeout=self.fetch_settings.timeout_seconds,
        )
        if resp.status_code >= 400:
            raise FetchError("http_error", f"资源返回 HTTP {resp.status_code}", resp.status_code)
        body = resp.content or b""
        if len(body) > MAX_ASSET_BYTES:
            raise FetchError("too_large", "资源超过 10 MiB")
        return Asset(url=url, content=body, content_type=resp.headers.get("content-type", ""))

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
