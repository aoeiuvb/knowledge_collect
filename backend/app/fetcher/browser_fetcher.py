"""浏览器抓取：Camoufox（反检测 Firefox）真实渲染。

- 浏览器实例懒启动、进程内复用、空闲自动关闭；按「是否走代理」分别维护实例与上下文。
- geoip 根据代理出口 IP 对齐时区/语言/地理位置，保持指纹自洽。
- 遇到人机验证时支持弹出可见窗口由人工完成验证，并保留同会话 Cookie 供后续抓取复用。
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import sys
import time
from typing import Any
from urllib.parse import urldefrag

from playwright.async_api import Error as PlaywrightError

from app.core.net import ProxyMode, SSRFBlockedError, async_validate_public_url, resolve_proxy
from app.core.runtime_settings import FetchSettings, ProxySettings
from app.fetcher.base import FetchError, FetchResult, domain_of
from app.fetcher.browser_input import BrowserInput
from app.fetcher.browser_session import BrowserChallenge, BrowserSession
from app.fetcher.detect import detect, is_challenge, visible_text_length
from app.fetcher.http_fetcher import decode_body
from app.fetcher.manual_verify import ManualVerifyBroker

log = logging.getLogger(__name__)
_PROXY_ENV_KEYS = {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
_COOKIE_FIELDS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")
_LINK_NEXT_RE = re.compile(r"<link\b[^>]*\brel=[\"']?[^\"'>]*\bnext\b[^\"'>]*[\"']?[^>]*>", re.I)
_CHALLENGE_WAIT_SECONDS = 8
_CHALLENGE_POLL_SECONDS = 0.5


async def _response_metadata(response: Any) -> tuple[int, dict[str, str], str]:
    headers = {k.lower(): v for k, v in (await response.all_headers()).items()} if response else {}
    return response.status if response else 200, headers, headers.get("content-type", "text/html; charset=utf-8")


async def _raw_response_body(response: Any, content_type: str) -> bytes | None:
    mime = content_type.split(";", 1)[0].strip().lower()
    if response is None or not (
        mime == "application/json" or mime.endswith("+json") or mime in ("text/plain", "text/markdown", "text/x-markdown")
    ):
        return None
    try:
        return await response.body() or None
    except PlaywrightError:
        return None


def _preserve_initial_next_links(rendered_html: str, initial_html: str | None) -> str:
    """若 SPA 渲染后清除了初始服务端 HTML 中的 <link rel="next">，原样补回 <head> 供通用分页提取。"""
    if not initial_html or _LINK_NEXT_RE.search(rendered_html):
        return rendered_html
    tags = _LINK_NEXT_RE.findall(initial_html[:20000])
    if not tags:
        return rendered_html
    injected = "\n".join(tags)
    m = re.search(r"<head[^>]*>", rendered_html, re.I)
    return rendered_html[: m.end()] + "\n" + injected + rendered_html[m.end() :] if m else injected + rendered_html


def _has_display() -> bool:
    if sys.platform != "linux":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _sanitize_cookies(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in raw:
        item = {k: c[k] for k in _COOKIE_FIELDS if k in c and c[k] is not None}
        if item.get("name") and item.get("domain"):
            out.append(item)
    return out


def _merge_cookies(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c in existing:
        merged[(c["name"], c["domain"], c.get("path", "/"))] = c
    for c in incoming:
        merged[(c["name"], c["domain"], c.get("path", "/"))] = c
    return list(merged.values())


def _cookie_matches_host(cookie_domain: str, host: str) -> bool:
    d = cookie_domain.lstrip(".").lower()
    h = host.lower()
    return bool(d and h and (h == d or h.endswith("." + d)))


class _BrowserHandle:
    def __init__(self, manager: Any, browser: Any, context: Any) -> None:
        self.manager = manager
        self.browser = browser
        self.context = context
        self.last_used = time.monotonic()
        self.active_pages = 0


class BrowserFetcher:
    def __init__(
        self,
        fetch_settings: FetchSettings,
        proxy_settings: ProxySettings,
        *,
        verify_broker: ManualVerifyBroker | None = None,
        cookie_jar: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.fetch_settings = fetch_settings
        self.proxy_settings = proxy_settings
        self.verify_broker = verify_broker
        self._cookies: dict[str, list[dict[str, Any]]] = cookie_jar if cookie_jar is not None else {}
        self._handles: dict[str, _BrowserHandle] = {}
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task | None = None

    def has_cookies(self, url: str, proxy_mode: ProxyMode = "auto") -> bool:
        proxy = resolve_proxy(self.proxy_settings, url, proxy_mode)
        key = proxy or "direct"
        host = domain_of(url)
        return any(_cookie_matches_host(c.get("domain", ""), host) for c in self._cookies.get(key, ()))

    @staticmethod
    async def _apply_cookies(context: Any, cookies: list[dict[str, Any]]) -> None:
        if not cookies:
            return
        try:
            await context.add_cookies(cookies)
        except Exception:  # noqa: BLE001
            # 单条 Cookie 异常时不阻断其余 Cookie 恢复
            for item in cookies:
                try:
                    await context.add_cookies([item])
                except Exception:  # noqa: BLE001
                    continue

    async def _save_cookies(self, key: str, context: Any) -> None:
        try:
            raw = await context.cookies()
        except Exception as exc:  # noqa: BLE001
            log.debug("读取浏览器 Cookie 失败：%s", exc)
            return
        sanitized = _sanitize_cookies(raw)
        if not sanitized:
            return
        merged = _merge_cookies(self._cookies.get(key, []), sanitized)
        self._cookies[key] = merged
        handle = self._handles.get(key)
        if handle is not None and handle.context is not context and handle.browser.is_connected():
            await self._apply_cookies(handle.context, merged)

    async def _launch(self, proxy: str | None, *, headless: bool | None = None) -> _BrowserHandle:
        from camoufox.async_api import AsyncCamoufox

        key = proxy or "direct"
        use_headless = self.fetch_settings.browser_headless if headless is None else headless
        kwargs: dict[str, Any] = {
            "headless": use_headless,
            "humanize": True,
            "locale": "zh-CN",
            "i_know_what_im_doing": True,
        }
        if proxy:
            kwargs["proxy"] = {"server": proxy}
            try:
                manager = AsyncCamoufox(geoip=True, **kwargs)
                browser = await manager.__aenter__()
            except Exception as exc:  # geoip 探测失败时退化为不对齐地理信息
                log.warning("Camoufox geoip 启动失败，改为普通模式：%s", exc)
                manager = AsyncCamoufox(**kwargs)
                browser = await manager.__aenter__()
        else:
            # 直连时剥离进程环境代理并显式关闭 Firefox 代理，防止系统 HTTP_PROXY 泄漏
            kwargs["firefox_user_prefs"] = {"network.proxy.type": 0}
            kwargs["env"] = {k: v for k, v in os.environ.items() if k.lower() not in _PROXY_ENV_KEYS}
            manager = AsyncCamoufox(**kwargs)
            browser = await manager.__aenter__()
        try:
            context = await browser.new_context()
            await self._apply_cookies(context, self._cookies.get(key, []))
        except BaseException:
            await manager.__aexit__(None, None, None)
            raise
        return _BrowserHandle(manager, browser, context)

    async def _get_handle(self, proxy: str | None) -> _BrowserHandle:
        key = proxy or "direct"
        async with self._lock:
            handle = self._handles.get(key)
            if handle is None or not handle.browser.is_connected():
                handle = await self._launch(proxy)
                self._handles[key] = handle
            handle.last_used = time.monotonic()
            if self._reaper is None or self._reaper.done():
                self._reaper = asyncio.create_task(self._reap_idle())
            return handle

    async def _reap_idle(self) -> None:
        while self._handles:
            await asyncio.sleep(30)
            idle = self.fetch_settings.browser_idle_seconds
            async with self._lock:
                for key, handle in list(self._handles.items()):
                    if handle.active_pages == 0 and time.monotonic() - handle.last_used > idle:
                        await self._save_cookies(key, handle.context)
                        await self._close_handle(handle)
                        self._handles.pop(key, None)

    @staticmethod
    async def _close_handle(handle: _BrowserHandle) -> None:
        try:
            await handle.context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            await handle.manager.__aexit__(None, None, None)
        except Exception as exc:  # noqa: BLE001
            log.debug("关闭浏览器失败：%s", exc)

    async def _validate_url(self, url: str) -> None:
        try:
            await async_validate_public_url(url, allow_private=self.fetch_settings.allow_private_hosts)
        except SSRFBlockedError as exc:
            raise FetchError("ssrf_blocked", str(exc)) from exc

    async def _attach_ssrf_route_guard(self, page: Any) -> None:
        """拦截浏览器内部发起的私网/回环/本地文件子请求与跳转，防止页面脚本或 302 触发 SSRF。"""
        if self.fetch_settings.allow_private_hosts or not hasattr(page, "route"):
            return

        async def _guard(route: Any) -> None:
            req_url = str(getattr(route.request, "url", "") or "")
            if req_url.startswith(("data:", "blob:", "about:")):
                await route.continue_()
                return
            try:
                await async_validate_public_url(req_url, allow_private=False)
            except SSRFBlockedError:
                log.warning("浏览器 SSRF 拦截子请求：%s", req_url)
                await route.abort("blockedbyclient")
                return
            await route.continue_()

        await page.route("**/*", _guard)

    async def fetch(
        self, url: str, *, referer: str | None = None, proxy_mode: ProxyMode = "auto",
        retain_challenge: bool = False,
    ) -> FetchResult:
        await self._validate_url(url)
        proxy = resolve_proxy(self.proxy_settings, url, proxy_mode)
        key = proxy or "direct"
        handle = await self._get_handle(proxy)
        started = time.monotonic()
        timeout_ms = self.fetch_settings.timeout_seconds * 1000
        page = await handle.context.new_page()
        handle.active_pages += 1
        retained = False
        latest_response = None

        def _on_response(response: Any) -> None:
            nonlocal latest_response
            # 验证 iframe 或页面接口的响应不代表主文档已经加载。
            if not response.request.is_navigation_request() or 300 <= response.status < 400:
                return
            try:
                if response.frame == page.main_frame:
                    latest_response = response
            except PlaywrightError:
                pass

        try:
            await self._attach_ssrf_route_guard(page)
            page.on("response", _on_response)
            try:
                response = await page.goto(url, referer=referer, timeout=timeout_ms, wait_until="domcontentloaded")
            except Exception as exc:  # noqa: BLE001
                raise FetchError("browser_error", f"浏览器打开页面失败：{exc}") from exc
            if page.url and page.url.startswith(("http://", "https://")):
                await self._validate_url(page.url)

            status, headers, content_type = await _response_metadata(response)
            # 优先保留 JSON、纯文本和 Markdown 的原始响应，避免浏览器的展示包装。
            raw_body = None
            if not is_challenge(status, headers, "", content_type):
                raw_body = await _raw_response_body(response, content_type)
            if raw_body is not None:
                await self._save_cookies(key, handle.context)
                return FetchResult(
                    url=url,
                    final_url=page.url,
                    status=status,
                    content_type=content_type,
                    body=raw_body,
                    text=decode_body(raw_body, content_type),
                    engine="browser",
                    headers=headers,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )

            await self._settle(page)
            response = latest_response or response
            status, headers, content_type = await _response_metadata(response)
            html = await page.content()
            challenged = status not in (404, 410) and is_challenge(status, headers, html, content_type)
            if challenged:
                try:
                    async with asyncio.timeout(_CHALLENGE_WAIT_SECONDS):
                        while challenged:
                            await asyncio.sleep(_CHALLENGE_POLL_SECONDS)
                            candidate = latest_response or response
                            if candidate is response:
                                candidate_status, candidate_headers, candidate_type = status, headers, content_type
                            else:
                                candidate_status, candidate_headers, candidate_type = await _response_metadata(candidate)
                                if urldefrag(candidate.url)[0] != urldefrag(page.url)[0]:
                                    continue
                            try:
                                candidate_html = await page.content()
                            except PlaywrightError as exc:
                                if "page is navigating" not in str(exc).lower():
                                    raise
                                continue
                            if candidate is not (latest_response or response):
                                continue
                            response = candidate
                            status, headers, content_type = candidate_status, candidate_headers, candidate_type
                            html = candidate_html
                            challenged = status not in (404, 410) and is_challenge(status, headers, html, content_type)
                except TimeoutError:
                    pass

            if challenged and retain_challenge:
                session = BrowserSession(
                    self, handle, page, url=url, proxy_mode=proxy_mode, key=key,
                    response=response, initial_html=html, latest_response=lambda: latest_response or response,
                    started=started,
                )
                retained = True
                raise BrowserChallenge(session, status)

            if not challenged and status < 400:
                raw_body = await _raw_response_body(response, content_type)
                if raw_body is None:
                    await self._auto_scroll(page)
                    if latest_response is not None and latest_response is not response:
                        response = latest_response
                        status, headers, content_type = await _response_metadata(response)
                    initial_html = None
                    if response is not None:
                        try:
                            initial_html = await response.text()
                        except Exception:  # noqa: BLE001
                            pass
                    html = _preserve_initial_next_links(await page.content(), initial_html)
            final_url = page.url
            if final_url.startswith(("http://", "https://")):
                await self._validate_url(final_url)
            await self._save_cookies(key, handle.context)
            return FetchResult(
                url=url,
                final_url=final_url,
                status=status,
                content_type=content_type,
                body=raw_body if raw_body is not None else html.encode("utf-8"),
                text=decode_body(raw_body, content_type) if raw_body is not None else html,
                engine="browser",
                headers=headers,
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
        finally:
            if not retained:
                try:
                    await page.close()
                finally:
                    handle.active_pages -= 1
                    handle.last_used = time.monotonic()

    async def fetch_manual(
        self,
        url: str,
        *,
        referer: str | None = None,
        proxy_mode: ProxyMode = "auto",
        run_id: int | None = None,
        on_event: Any = None,
    ) -> FetchResult:
        """弹出可见 Camoufox 窗口，等待用户在前端确认完成人机验证后继续读取页面并保留会话 Cookie。"""
        if self.verify_broker is None:
            raise FetchError("challenge", "未配置人工验证协调器，无法启动人工验证流程。")
        if not _has_display():
            raise FetchError(
                "challenge",
                "检测到人机验证，但当前运行环境无图形界面（未检测到 DISPLAY / WAYLAND_DISPLAY），无法弹出可见浏览器窗口。"
                "若在桌面 Docker 环境运行，可在 .env 中将 KC_ENABLE_X11 设为 1 并执行 ./scripts/docker.sh up 后重试人工验证。",
            )
        await self._validate_url(url)

        proxy = resolve_proxy(self.proxy_settings, url, proxy_mode)
        key = proxy or "direct"
        started = time.monotonic()
        timeout_ms = self.fetch_settings.timeout_seconds * 1000
        verify_timeout = max(30, int(self.fetch_settings.manual_verify_timeout_seconds))

        temp_handle: _BrowserHandle | None = None
        if self.fetch_settings.browser_headless:
            temp_handle = await self._launch(proxy, headless=False)
            active_handle = temp_handle
        else:
            active_handle = await self._get_handle(proxy)

        page = await active_handle.context.new_page()
        await self._attach_ssrf_route_guard(page)
        page_closed = asyncio.Event()
        mark_closed = lambda *_: page_closed.set()
        page.on("close", mark_closed)
        if temp_handle is not None:
            active_handle.context.on("close", mark_closed)
        latest: dict[str, Any] = {"response": None, "status": 200, "navigated": False}
        initial_done = False

        def _on_response(resp: Any) -> None:
            try:
                if resp.request.is_navigation_request() and resp.frame == page.main_frame:
                    latest["response"] = resp
                    latest["status"] = resp.status
                    if initial_done:
                        latest["navigated"] = True
            except Exception:  # noqa: BLE001
                pass

        page.on("response", _on_response)

        try:
            initial_html: str | None = None
            try:
                initial_resp = await page.goto(url, referer=referer, timeout=timeout_ms, wait_until="domcontentloaded")
                if initial_resp is not None and latest["response"] is None:
                    latest["response"] = initial_resp
                    latest["status"] = initial_resp.status
            except Exception as exc:  # noqa: BLE001
                raise FetchError("browser_error", f"打开人工验证窗口失败：{exc}") from exc
            initial_done = True

            deadline = time.monotonic() + verify_timeout
            retry_hint: str | None = None
            while True:
                remaining = int(deadline - time.monotonic())
                if remaining <= 0:
                    raise FetchError("challenge_timeout", f"人工验证等待超时（{verify_timeout} 秒），已停止抓取。")
                if page_closed.is_set() or page.is_closed():
                    raise FetchError("challenge_cancelled", "人工验证浏览器窗口已关闭，已取消本次抓取。")

                pending = self.verify_broker.create(
                    url=page.url or url,
                    run_id=run_id,
                    timeout_seconds=remaining,
                    hint=retry_hint,
                )
                if on_event:
                    on_event(
                        retry_hint
                        or f"检测到人机验证，已弹出可见浏览器窗口，请完成验证后在页面点击「继续抓取」（剩余 {remaining} 秒）"
                    )
                try:
                    outcome = await self.verify_broker.wait(pending, on_window_closed=page_closed)
                finally:
                    self.verify_broker.cleanup(pending.id)

                if outcome == "cancel":
                    raise FetchError("challenge_cancelled", "已放弃本次人工验证。")
                if outcome == "timeout":
                    raise FetchError("challenge_timeout", f"人工验证等待超时（{verify_timeout} 秒），已停止抓取。")
                if outcome == "window_closed" or page.is_closed():
                    raise FetchError("challenge_cancelled", "人工验证浏览器窗口已关闭，已取消本次抓取。")

                if on_event:
                    on_event("收到人工验证完成确认，正在读取页面内容…")
                await self._settle(page)
                html = await page.content()
                resp_obj = latest.get("response")
                status = resp_obj.status if resp_obj is not None else int(latest.get("status", 200))
                try:
                    headers = await resp_obj.all_headers() if resp_obj is not None else {}
                except Exception:  # noqa: BLE001
                    headers = {}
                content_type = headers.get("content-type", "text/html; charset=utf-8")

                # 页内 XHR/JS 解锁验证时主文档未重新导航，避免误用初始响应的 403/验证头
                if not latest["navigated"] and (status >= 400 or detect(status, headers, html, content_type) == "challenge"):
                    dom_verdict = detect(200, {}, html, content_type)
                    text_len, _ = visible_text_length(html)
                    if dom_verdict != "challenge" and text_len >= 50:
                        status = 200
                        headers = {k: v for k, v in headers.items() if k.lower() != "cf-mitigated"}

                if detect(status, headers, html, content_type) == "challenge":
                    retry_hint = "当前页面似乎仍在验证状态，请确认验证通过并加载出正文后再点击「继续抓取」。"
                    continue

                await self._auto_scroll(page)
                if resp_obj is not None:
                    try:
                        initial_html = await resp_obj.text()
                    except Exception:  # noqa: BLE001
                        initial_html = None
                html = _preserve_initial_next_links(await page.content(), initial_html)
                await self._save_cookies(key, active_handle.context)
                return FetchResult(
                    url=url,
                    final_url=page.url,
                    status=status,
                    content_type=content_type,
                    body=html.encode("utf-8"),
                    text=html,
                    engine="browser",
                    headers=headers,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
        finally:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:  # noqa: BLE001
                pass
            if temp_handle is not None:
                await self._close_handle(temp_handle)

    @staticmethod
    async def _settle(page: Any) -> None:
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        last = -1
        for _ in range(10):
            length = await page.evaluate("document.body ? document.body.innerText.length : 0")
            if length == last and length > 0:
                return
            last = length
            await asyncio.sleep(0.6)

    @staticmethod
    async def _auto_scroll(page: Any) -> None:
        """使用滚轮逐屏触发懒加载，高度稳定后按快捷键回到顶部。"""
        try:
            gesture = BrowserInput(page)
            stable = 0
            last_height = -1
            for _ in range(40):
                view = await page.evaluate(
                    "() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, y: scrollY})"
                )
                if view["height"] == last_height and view["y"] + view["viewport"] >= view["height"] - 2:
                    stable += 1
                    if stable >= 2:
                        break
                else:
                    stable = 0
                last_height = view["height"]
                await gesture.scroll(max(300, int(view["viewport"] * random.uniform(0.65, 0.9))))
            await gesture.pause()
            await page.keyboard.press("ControlOrMeta+Home", delay=random.randint(65, 150))
        except Exception:  # noqa: BLE001
            pass

    async def close(self) -> None:
        async with self._lock:
            for handle in self._handles.values():
                await self._close_handle(handle)
            self._handles.clear()
        if self._reaper:
            self._reaper.cancel()
