"""抓取策略：HTTP 指纹抓取为主，代理被拒时自动尝试直连，JS 渲染页升级到 Camoufox，人机验证支持人工处理；按域名记忆偏好。"""

from __future__ import annotations

import logging
from typing import Any, Protocol

from app.core.net import ProxyMode, SSRFBlockedError, async_validate_public_url
from app.fetcher.base import (
    Asset,
    DomainProfileStore,
    FetchError,
    FetchMode,
    FetchResult,
    MemoryDomainProfileStore,
    domain_of,
)
from app.fetcher.detect import detect
from app.fetcher.ratelimit import DomainRateLimiter

log = logging.getLogger(__name__)

NON_INTERACTIVE_CHALLENGE_MESSAGE = "短暂等待后，目标站点仍要求人机验证。本次抓取已跳过。"


class _EngineFetcher(Protocol):
    async def fetch(
        self, url: str, *, referer: str | None = None, proxy_mode: ProxyMode = "auto",
        retain_challenge: bool = False,
    ) -> FetchResult: ...

    async def close(self) -> None: ...


class FetchStrategy:
    def __init__(
        self,
        http: Any,
        browser: _EngineFetcher | None,
        profiles: DomainProfileStore | None = None,
        limiter: DomainRateLimiter | None = None,
        on_event: Any = None,
    ) -> None:
        self.http = http
        self.browser = browser
        self.profiles = profiles or MemoryDomainProfileStore()
        self.limiter = limiter or DomainRateLimiter(0, 0)
        self.on_event = on_event

    def _emit(self, message: str) -> None:
        if self.on_event:
            self.on_event(message)

    def _will_use_proxy(self, url: str, proxy_mode: ProxyMode) -> bool:
        resolver = getattr(self.http, "resolve", None)
        return bool(resolver(url, proxy_mode)) if callable(resolver) else False

    async def _run_manual_verify(
        self,
        url: str,
        domain: str,
        *,
        referer: str | None,
        proxy_mode: ProxyMode,
        used_proxy: bool,
        run_id: int | None,
        emit: Any,
        status: int | None,
    ) -> FetchResult:
        manual_fn = getattr(self.browser, "fetch_manual", None)
        if not callable(manual_fn):
            raise FetchError("challenge", "当前浏览器抓取器不支持人工验证。", status)
        emit(f"启动可见 Camoufox 窗口进行人工验证：{url}" + ("（直连）" if not used_proxy else ""))
        result = await manual_fn(
            url,
            referer=referer,
            proxy_mode=proxy_mode,
            run_id=run_id,
            on_event=emit,
        )
        if result.status >= 400:
            raise FetchError("http_error", f"人工验证后仍返回 HTTP {result.status}（站点拒绝访问）", result.status)
        await self.profiles.mark_browser(domain, "manual_verify")
        await self.profiles.record_success(domain, "browser")
        return result

    async def _guard_url(self, url: str) -> None:
        allow_private = bool(getattr(getattr(self.http, "fetch_settings", None), "allow_private_hosts", False))
        try:
            await async_validate_public_url(url, allow_private=allow_private)
        except SSRFBlockedError as exc:
            raise FetchError("ssrf_blocked", str(exc)) from exc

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
    ) -> FetchResult:
        await self._guard_url(url)
        emit = on_event or self._emit
        domain = domain_of(url)
        engine = mode if mode != "auto" else await self.profiles.preferred_engine(domain)
        effective_proxy: ProxyMode = (
            proxy_mode
            if proxy_mode != "auto"
            else ("direct" if await self.profiles.prefer_direct(domain) else "auto")
        )
        used_proxy = self._will_use_proxy(url, effective_proxy)
        http_challenge = False

        if engine == "http":
            await self.limiter.wait(domain)
            emit(f"HTTP 指纹抓取 {url}" + ("（直连）" if not used_proxy else ""))
            result = await self.http.fetch(url, referer=referer, proxy_mode=effective_proxy)
            verdict = detect(result.status, result.headers, result.text, result.content_type)
            if verdict == "ok":
                await self.profiles.record_success(domain, "http")
                return result
            if verdict == "not_found":
                raise FetchError("http_error", f"页面不存在（HTTP {result.status}）", result.status)

            # 代理访问被拒（如国内站点限制海外/机房代理 IP）时，尝试不走代理直连一次
            if verdict == "blocked" and proxy_mode == "auto" and used_proxy:
                emit(f"代理访问返回 HTTP {result.status}，尝试不走代理直连 {url}")
                timeout = min(getattr(getattr(self.http, "fetch_settings", None), "timeout_seconds", 10), 10)
                try:
                    direct_res = await self.http.fetch(
                        url, referer=referer, proxy_mode="direct", timeout_seconds=timeout
                    )
                except FetchError as exc:
                    emit(f"直连失败（{exc}），继续按原结果处理")
                else:
                    dv = detect(direct_res.status, direct_res.headers, direct_res.text, direct_res.content_type)
                    if dv == "ok":
                        await self.profiles.mark_direct(domain, f"proxy_http_{result.status}")
                        await self.profiles.record_success(domain, "http")
                        emit("直连成功，已记住该域名优先直连")
                        return direct_res
                    if dv in ("js_required", "challenge"):
                        await self.profiles.mark_direct(domain, f"proxy_http_{result.status}")
                        effective_proxy = "direct"
                        used_proxy = False
                        result, verdict = direct_res, dv

            if verdict == "challenge":
                if mode == "http" or self.browser is None:
                    raise FetchError("challenge", f"目标站点返回人机验证页面（HTTP {result.status}），当前模式未启用浏览器。", result.status)
                http_challenge = True
                emit("HTTP 返回人机验证页，先在浏览器中等待页面自行加载")
            elif mode == "http" or self.browser is None:
                raise FetchError(
                    "http_error" if verdict == "error" else verdict,
                    f"HTTP 抓取未通过（{verdict}，HTTP {result.status}）",
                    result.status,
                )
            else:
                emit(f"检测到 {verdict}（HTTP {result.status}），升级为 Camoufox 浏览器渲染")
                if verdict in ("blocked", "js_required"):
                    await self.profiles.mark_browser(domain, verdict)

        if self.browser is None:
            raise FetchError("browser_unavailable", "浏览器抓取不可用")
        await self.limiter.wait(domain)
        emit(f"Camoufox 浏览器渲染 {url}" + ("（直连）" if not used_proxy else ""))
        browser_options = {"retain_challenge": True} if retain_challenge else {}
        result = await self.browser.fetch(url, referer=referer, proxy_mode=effective_proxy, **browser_options)
        if detect(result.status, result.headers, result.text, result.content_type) == "challenge":
            if allow_manual_verify:
                return await self._run_manual_verify(
                    url,
                    domain,
                    referer=referer,
                    proxy_mode=effective_proxy,
                    used_proxy=used_proxy,
                    run_id=run_id,
                    emit=emit,
                    status=result.status,
                )
            raise FetchError("challenge", NON_INTERACTIVE_CHALLENGE_MESSAGE, result.status)
        if result.status >= 400:
            raise FetchError("http_error", f"浏览器渲染后仍返回 HTTP {result.status}（站点拒绝访问）", result.status)
        if http_challenge:
            await self.profiles.mark_browser(domain, "challenge")
        await self.profiles.record_success(domain, "browser")
        return result

    async def fetch_asset(
        self, url: str, *, referer: str | None = None, proxy_mode: ProxyMode = "auto"
    ) -> Asset:
        await self._guard_url(url)
        effective_proxy: ProxyMode = (
            proxy_mode
            if proxy_mode != "auto"
            else ("direct" if await self.profiles.prefer_direct(domain_of(url)) else "auto")
        )
        return await self.http.fetch_asset(url, referer=referer, proxy_mode=effective_proxy)

    async def close(self) -> None:
        await self.http.close()
        if self.browser is not None:
            await self.browser.close()
