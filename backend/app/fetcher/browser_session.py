"""保留验证页，供采集智能体在同一个 Camoufox 页面中观察、等待和点击。"""

from __future__ import annotations

import asyncio
import base64
import math
import time
from typing import Any, Callable, TYPE_CHECKING
from urllib.parse import urldefrag

from playwright.async_api import Error as PlaywrightError

from app.core.net import ProxyMode
from app.fetcher.base import FetchError, FetchResult
from app.fetcher.browser_input import BrowserInput
from app.fetcher.detect import detect, visible_text_length
from app.fetcher.http_fetcher import decode_body

if TYPE_CHECKING:
    from app.fetcher.browser_fetcher import BrowserFetcher, _BrowserHandle

_CONTROLS = (
    'button, input[type="checkbox"], input[type="radio"], input[type="button"], input[type="submit"], '
    'input:not([type]), input[type="text"], input[type="number"], textarea, [contenteditable="true"], '
    '[role="checkbox"], [role="radio"], [role="button"], [role="slider"]'
)
_CONTROL_DESCRIPTION = r"""el => ({
    role: el.getAttribute('role') || el.type || el.tagName.toLowerCase(),
    label: (el.getAttribute('aria-label') ||
        (el.getAttribute('aria-labelledby') || '').split(/\s+/)
            .map(id => document.getElementById(id)?.textContent || '').join(' ').trim() ||
        Array.from(el.labels || []).map(label => label.innerText).join(' ') ||
        el.innerText || el.placeholder || el.title || '').trim().slice(0, 180),
    checked: el.checked === true || el.getAttribute('aria-checked') === 'true',
    editable: el.isContentEditable || el.tagName === 'TEXTAREA' ||
        (el.tagName === 'INPUT' && ['text', 'number'].includes(el.type))
})"""


class BrowserChallenge(FetchError):
    def __init__(self, session: BrowserSession, status: int) -> None:
        super().__init__("challenge", "验证页面已保留，可继续观察、等待或点击。", status)
        self.session = session


class BrowserSession:
    def __init__(
        self, fetcher: BrowserFetcher, handle: _BrowserHandle, page: Any, *,
        url: str, proxy_mode: ProxyMode, key: str, response: Any, initial_html: str,
        latest_response: Callable[[], Any], started: float,
    ) -> None:
        self.fetcher = fetcher
        self.handle = handle
        self.page = page
        self.input = BrowserInput(page)
        self.url = url
        self.proxy_mode = proxy_mode
        self.key = key
        self.initial_response = response
        self.initial_html = initial_html
        self.latest_response = latest_response
        self.started = started
        self.closed = False
        self.actions = 0
        self.failed_attempts = 0
        self.attempt_submitted_at: float | None = None
        self.waited_seconds = 0
        self.screenshot_url: str | None = None
        self.screen_id = 0
        self._screen_view: dict[str, Any] | None = None
        self._next_ref = 0
        self._controls: dict[str, Any] = {}
        self._expiry = asyncio.create_task(self._expire())

    async def _expire(self) -> None:
        await asyncio.sleep(600)
        await self.close()

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if asyncio.current_task() is not self._expiry:
            self._expiry.cancel()
        self._controls.clear()
        self.screenshot_url = None
        self._screen_view = None
        try:
            await self.fetcher._save_cookies(self.key, self.handle.context)
        finally:
            try:
                await self.page.close()
            except PlaywrightError:
                pass
            finally:
                self.handle.active_pages -= 1
                self.handle.last_used = time.monotonic()

    async def read(self) -> tuple[FetchResult, str]:
        from app.fetcher.browser_fetcher import _raw_response_body, _response_metadata

        if self.closed or self.page.is_closed():
            raise FetchError("challenge_timeout", "浏览器会话已关闭或超过 10 分钟有效期。")
        await self.fetcher._validate_url(self.page.url)
        response = self.latest_response()
        status, headers, content_type = await _response_metadata(response)
        html = await self.page.content()
        # 响应事件可能早于新文档提交，等下一次观察再判断。
        if response is not self.latest_response() or (
            response is not None and urldefrag(response.url)[0] != urldefrag(self.page.url)[0]
        ):
            raise FetchError("browser_navigating", "页面正在导航，请使用 wait 等待加载完成。")
        verdict = detect(status, headers, html, content_type)
        if response is self.initial_response and html != self.initial_html and verdict == "challenge":
            # 某些验证通过 XHR 替换 DOM，原始 403/验证头已不反映当前正文。
            dom_verdict = detect(200, {}, html, content_type)
            text_length, _ = visible_text_length(html)
            if dom_verdict == "ok" and text_length >= 50:
                status = 200
                headers = {k: v for k, v in headers.items() if k != "cf-mitigated"}
                verdict = detect(status, headers, html, content_type)
        raw_body = None
        if verdict == "ok":
            raw_body = await _raw_response_body(response, content_type)
            if raw_body is None and visible_text_length(html)[0] < 50:
                verdict = "js_required"
        return FetchResult(
            url=self.url, final_url=self.page.url, status=status, content_type=content_type,
            body=raw_body if raw_body is not None else html.encode("utf-8"),
            text=decode_body(raw_body, content_type) if raw_body is not None else html,
            engine="browser", headers=headers,
            elapsed_ms=int((time.monotonic() - self.started) * 1000),
        ), verdict

    async def finish(self) -> FetchResult:
        from app.fetcher.browser_fetcher import _preserve_initial_next_links

        await self.fetcher._settle(self.page)
        await self.fetcher._auto_scroll(self.page)
        result, verdict = await self.read()
        if verdict != "ok":
            raise FetchError("challenge", "正文尚未稳定加载，请继续观察或等待。")
        if "html" in result.content_type:
            response = self.latest_response()
            try:
                initial_html = await response.text() if response else None
            except PlaywrightError:
                initial_html = None
            result.text = _preserve_initial_next_links(result.text, initial_html)
            result.body = result.text.encode("utf-8")
        return result

    async def observe(self) -> tuple[dict[str, Any], FetchResult | None]:
        self.screenshot_url = None
        self._screen_view = None
        for element in self._controls.values():
            try:
                await element.dispose()
            except PlaywrightError:
                pass
        self._controls.clear()
        try:
            result, verdict = await self.read()
        except PlaywrightError:
            if self.page.is_closed():
                raise FetchError("challenge_cancelled", "浏览器页面已关闭。")
            return {"state": "loading", "hint": "页面正在变化，请等待后再次观察。"}, None
        except FetchError as exc:
            if exc.code != "browser_navigating":
                raise
            return {"state": "loading", "hint": str(exc)}, None
        if verdict == "ok":
            return {"state": "ready"}, result
        if verdict not in ("challenge", "js_required"):
            raise FetchError("http_error", f"页面返回 HTTP {result.status}（{verdict}）。", result.status)

        frames = []
        for frame in self.page.frames[:16]:
            controls = []
            try:
                text = await frame.locator("body").inner_text(timeout=1000)
                elements = await frame.locator(_CONTROLS).element_handles()
                for element in elements:
                    if len(self._controls) >= 30 or not await element.is_visible() or not await element.is_enabled():
                        await element.dispose()
                        continue
                    description = await element.evaluate(_CONTROL_DESCRIPTION)
                    self._next_ref += 1
                    ref = str(self._next_ref)
                    self._controls[ref] = element
                    controls.append({"ref": ref, **description})
                frames.append({"url": frame.url, "text": text[:1500], "controls": controls})
            except PlaywrightError:
                continue
        screenshot_error = None
        try:
            view = await self._viewport()
            screenshot = await self.page.screenshot(type="jpeg", quality=85, scale="css", timeout=5000)
            if view == await self._viewport():
                self.screen_id += 1
                self._screen_view = view
                self.screenshot_url = "data:image/jpeg;base64," + base64.b64encode(screenshot).decode("ascii")
            else:
                screenshot_error = "截图时页面位置发生变化，请重新 inspect。"
        except PlaywrightError:
            screenshot_error = "截图暂时失败，请重新 inspect；可继续使用已识别的控件 ref。"
        return {
            "state": verdict, "url": result.final_url, "status": result.status,
            "frames": frames, "actions_remaining": 60 - self.actions,
            "failed_attempts": self.failed_attempts, "max_failed_attempts": 3,
            "attempt_pending": self.attempt_submitted_at is not None,
            "wait_seconds_remaining": 120 - self.waited_seconds,
            "screen_id": self.screen_id if self.screenshot_url else None,
            "viewport": self._screen_view, "screenshot_error": screenshot_error,
            "hint": "按最新截图选图、顺序点选、输入验证码、拖动或长按。坐标为截图左上角起的 CSS 像素。提交后先 wait，再根据失败反馈调用 retry(reason) 记录一轮失败。",
        }, None

    @property
    def exhausted(self) -> bool:
        return self.failed_attempts >= 3 or self.actions >= 60 or self.waited_seconds >= 120

    async def _viewport(self) -> dict[str, Any]:
        view = await self.page.evaluate("() => ({width: innerWidth, height: innerHeight, scroll_x: scrollX, scroll_y: scrollY})")
        return {**view, "url": self.page.url}

    async def _check_screen(self, screen_id: int | None) -> dict[str, Any]:
        if type(screen_id) is not int or self._screen_view is None or screen_id != self.screen_id or self._screen_view != await self._viewport():
            raise FetchError("browser_screen", "截图已失效，请先 inspect 并使用最新 screen_id 与坐标。")
        return self._screen_view

    @staticmethod
    def _point(x: Any, y: Any, view: dict[str, Any]) -> tuple[float, float]:
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            raise FetchError("browser_coordinates", "坐标必须为数值。")
        if not math.isfinite(x) or not math.isfinite(y) or not (0 <= x < view["width"] and 0 <= y < view["height"]):
            raise FetchError("browser_coordinates", "坐标超出当前截图范围。")
        return float(x), float(y)

    async def act(
        self, action: str, *, ref: str = "", seconds: int = 5, screen_id: int | None = None,
        x: float | None = None, y: float | None = None, to_x: float | None = None, to_y: float | None = None,
        submit: bool | None = None, reason: str = "", delta_y: int = 400,
        text: str = "", key: str = "", duration_ms: int = 1000, path: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], FetchResult | None]:
        if self.closed or self.page.is_closed():
            raise FetchError("challenge_timeout", "浏览器会话已关闭或过期。")
        if action in ("click", "drag", "scroll", "hold", "type", "press") and self.exhausted:
            raise FetchError("challenge_exhausted", "自动验证已达到尝试上限，转人工处理或关闭会话。")
        if action in ("click", "drag", "hold", "type", "press") and self.attempt_submitted_at is not None:
            raise FetchError("browser_attempt", "上一轮已提交，请先 wait 观察结果；确认失败后用 retry(reason) 开始下一轮。")
        if action == "click":
            await self.fetcher._validate_url(self.page.url)
            if ref:
                element = self._controls.pop(ref, None)
                if element is None:
                    raise FetchError("browser_ref", "ref 已失效，请先 inspect 并使用最新控件编号。")
                self.actions += 1
                self._screen_view = None
                self.screenshot_url = None
                try:
                    description = await element.evaluate(_CONTROL_DESCRIPTION)
                    if not description["checked"]:
                        await self.input.click_element(element)
                finally:
                    await element.dispose()
            else:
                view = await self._check_screen(screen_id)
                point = self._point(x, y, view)
                self.actions += 1
                self._screen_view = None
                self.screenshot_url = None
                await self.input.click(*point)
            if submit:
                self.attempt_submitted_at = time.monotonic()
        elif action in ("drag", "hold"):
            await self.fetcher._validate_url(self.page.url)
            view = await self._check_screen(screen_id)
            start = self._point(x, y, view)
            if type(duration_ms) is not int or not 200 <= duration_ms <= 10000:
                raise FetchError("browser_duration", "duration_ms 必须为 200～10000 的整数。")
            points = [start]
            if action == "drag":
                if path is not None and (not isinstance(path, list) or len(path) > 20):
                    raise FetchError("browser_path", "path 必须为最多 20 个坐标点的数组。")
                for point in path or []:
                    if not isinstance(point, dict):
                        raise FetchError("browser_path", "path 中每个点必须提供 x、y。")
                    points.append(self._point(point.get("x"), point.get("y"), view))
                points.append(self._point(to_x, to_y, view))
            self.actions += 1
            self._screen_view = None
            self.screenshot_url = None
            if action == "drag":
                await self.input.drag(points, duration_ms)
            else:
                await self.input.hold(*start, duration_ms)
            if submit is not False:
                self.attempt_submitted_at = time.monotonic()
        elif action in ("type", "press"):
            if action == "type" and (not isinstance(text, str) or not 1 <= len(text) <= 64):
                raise FetchError("browser_text", "验证码 text 必须为 1～64 个字符。")
            if action == "press" and key not in ("Enter", "Tab", "Space", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Backspace", "Escape"):
                raise FetchError("browser_key", "key 必须为 Enter、Tab、Space、方向键、Backspace 或 Escape。")
            await self.fetcher._validate_url(self.page.url)
            element = self._controls.pop(ref, None)
            if element is None:
                raise FetchError("browser_ref", "ref 已失效，请先 inspect 并使用最新控件编号。")
            try:
                if action == "type":
                    description = await element.evaluate(_CONTROL_DESCRIPTION)
                    if not description.get("editable"):
                        raise FetchError("browser_text", "该 ref 不是可输入的验证码控件。")
                self.actions += 1
                self._screen_view = None
                self.screenshot_url = None
                if action == "type":
                    await self.input.type_text(element, text)
                else:
                    await self.input.press(element, key)
                if submit:
                    self.attempt_submitted_at = time.monotonic()
            finally:
                await element.dispose()
        elif action == "scroll":
            if isinstance(delta_y, bool) or not isinstance(delta_y, int) or not -1500 <= delta_y <= 1500:
                raise FetchError("browser_scroll", "delta_y 必须为 -1500～1500 的整数。")
            self.actions += 1
            self._screen_view = None
            self.screenshot_url = None
            await self.input.scroll(delta_y)
            await asyncio.sleep(0.2)
        elif action == "retry":
            if self.attempt_submitted_at is None or not reason.strip():
                raise FetchError("browser_attempt", "请先提交本轮验证，并在 reason 中描述观察到的失败反馈。")
            if time.monotonic() - self.attempt_submitted_at < 3:
                raise FetchError("browser_attempt", "提交后请先 wait 至少 3 秒，让验证结果加载完成。")
            state, result = await self.observe()
            if result is not None or state.get("state") == "loading":
                return state, result
            self.failed_attempts += 1
            self.attempt_submitted_at = None
            state["failed_attempts"] = self.failed_attempts
            state["attempt_pending"] = False
            state["retry_reason"] = reason[:500]
            return state, None
        elif action == "wait":
            if not 1 <= seconds <= 15 or self.waited_seconds + seconds > 120:
                raise FetchError("browser_wait", "每次等待 1～15 秒，每个页面累计最多等待 120 秒。")
            self.waited_seconds += seconds
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                await asyncio.sleep(min(0.5, max(0, deadline - time.monotonic())))
                try:
                    result, verdict = await self.read()
                    if verdict == "ok":
                        return {"state": "ready"}, result
                except PlaywrightError:
                    continue
                except FetchError as exc:
                    if exc.code != "browser_navigating":
                        raise
        elif action != "inspect":
            raise FetchError("browser_action", "action 必须为 inspect / wait / click / drag / hold / type / press / scroll / retry。")
        return await self.observe()
