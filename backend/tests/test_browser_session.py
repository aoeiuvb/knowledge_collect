from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.runtime_settings import FetchSettings, ProxySettings, RuntimeSettings
from app.fetcher.base import FetchError, MemoryDomainProfileStore
from app.fetcher.browser_fetcher import BrowserFetcher
from app.fetcher.browser_session import BrowserChallenge, BrowserSession
from app.services.agent_tools import build_agent_tools
from app.services.agent_workspace import AgentWorkspace
from tests.conftest import ARTICLE_HTML, CF_HTML


class Checkbox:
    def __init__(self, page):
        self.page = page
        self.clicks = 0

    async def is_visible(self):
        return True

    async def is_enabled(self):
        return True

    async def evaluate(self, script):
        return {"role": "checkbox", "label": "Verify you are human", "checked": False}

    async def click(self, **kwargs):
        self.clicks += 1
        self.page.html = ARTICLE_HTML

    async def hover(self, **kwargs):
        pass

    async def dispose(self):
        pass


class Frame:
    url = "https://verify.example.com/widget"

    def __init__(self, page):
        self.checkbox = Checkbox(page)

    def locator(self, selector):
        return self

    async def inner_text(self, **kwargs):
        return "Verify you are human"

    async def element_handles(self):
        return [self.checkbox]


class Page:
    url = "https://example.com/protected"
    html = CF_HTML
    closed = False

    def __init__(self):
        self.frames = [Frame(self)]
        self.mouse = SimpleNamespace(
            click=AsyncMock(), move=AsyncMock(), down=AsyncMock(), up=AsyncMock(), wheel=AsyncMock(),
        )

    async def evaluate(self, script):
        return {"width": 800, "height": 600, "scroll_x": 0, "scroll_y": 0}

    async def screenshot(self, **kwargs):
        return b"test screenshot"

    async def content(self):
        return self.html

    def is_closed(self):
        return self.closed

    async def close(self):
        self.closed = True


def make_session():
    page = Page()
    response = SimpleNamespace(
        url=page.url, status=403,
        all_headers=AsyncMock(return_value={"content-type": "text/html", "cf-mitigated": "challenge"}),
        text=AsyncMock(return_value=CF_HTML),
    )
    handle = SimpleNamespace(context=object(), active_pages=1, last_used=0)
    fetcher = SimpleNamespace(
        _validate_url=AsyncMock(), _save_cookies=AsyncMock(),
        _settle=AsyncMock(), _auto_scroll=AsyncMock(), fetch_manual=AsyncMock(),
    )
    return BrowserSession(
        fetcher, handle, page, url=page.url, proxy_mode="direct", key="direct",
        response=response, initial_html=CF_HTML, latest_response=lambda: response, started=time.monotonic(),
    )


async def test_agent_clicks_retained_iframe_and_caches_result_without_refetch():
    session = make_session()
    fetcher = SimpleNamespace(
        fetch=AsyncMock(side_effect=BrowserChallenge(session, 403)), profiles=MemoryDomainProfileStore(),
    )
    container = SimpleNamespace(settings=RuntimeSettings(), fetcher=fetcher)
    ctx = SimpleNamespace(allow_manual_verify=True, run_id=1, log=lambda *args, **kwargs: None)
    ws = AgentWorkspace(task_id=1, prompt=session.url, force=False, max_sources=20)
    tools = build_agent_tools(container, ctx, ws, llm_tasks=None, writer=None)
    try:
        opened = await tools.dispatch("fetch_url", json.dumps({"url": session.url}))
        state = json.loads(opened.content)
        assert opened.images[0].startswith("data:image/jpeg;base64,")
        assert state["session_id"] == 1 and not state["manual_available"]
        assert ws.raws == {} and not session.closed
        ref = state["frames"][0]["controls"][0]["ref"]
        assert state["frames"][0]["url"] == "https://verify.example.com/widget"
        solved = await tools.dispatch("browser_interact", json.dumps({"session_id": 1, "action": "click", "ref": ref}))
        assert "raw_id=1" in solved.content and ws.raws[1].status == 200
        assert "Flink 2.0" in ws.raws[1].text
        assert session.closed and session.page.closed and session.handle.active_pages == 0
        session.fetcher._save_cookies.assert_awaited_once()
        assert await fetcher.profiles.preferred_engine("example.com") == "browser"
        repeated = await tools.dispatch("fetch_url", json.dumps({"url": session.url}))
        assert "复用缓存" in repeated.content and len(ws.raws) == 1
        fetcher.fetch.assert_awaited_once()
        assert fetcher.fetch.call_args.kwargs["retain_challenge"] is True
    finally:
        await ws.close_browser_sessions()


async def test_session_waits_for_environment_check_and_cleans_up():
    session = make_session()
    try:
        asyncio.get_running_loop().call_later(0.01, setattr, session.page, "html", ARTICLE_HTML)
        state, result = await session.act("wait", seconds=1)
        assert state["state"] == "ready" and result.status == 200
        assert session.page.frames[0].checkbox.clicks == 0
        assert session.waited_seconds == 1
    finally:
        await session.close()
    assert session.page.closed and session.handle.active_pages == 0
    await session.close()
    assert session.handle.active_pages == 0


async def test_session_rejects_stale_controls_and_bounds_waiting():
    session = make_session()
    try:
        state, _ = await session.observe()
        stale_ref = state["frames"][0]["controls"][0]["ref"]
        await session.observe()
        with pytest.raises(FetchError, match="ref 已失效"):
            await session.act("click", ref=stale_ref)
        session.waited_seconds = 120
        with pytest.raises(FetchError, match="累计最多"):
            await session.act("wait", seconds=1)
        session.actions = 60
        with pytest.raises(FetchError, match="尝试上限"):
            await session.act("click", ref="anything")
        assert session.page.frames[0].checkbox.clicks == 0
    finally:
        await session.close()


async def test_unchanged_challenge_dom_cannot_be_mistaken_for_inpage_success():
    session = make_session()
    session.page.html = "<html><body>Verification required. " + "Please finish the check. " * 6 + "</body></html>"
    session.initial_html = session.page.html
    try:
        state, result = await session.observe()
        assert state["state"] == "challenge" and result is None
    finally:
        await session.close()


async def test_image_selection_uses_latest_screenshot_and_counts_submission_once():
    session = make_session()
    try:
        state, _ = await session.observe()
        original_screen = state["screen_id"]
        for _ in range(5):
            state, _ = await session.act("click", screen_id=state["screen_id"], x=100, y=120)
        assert session.failed_attempts == 0 and session.attempt_submitted_at is None
        assert session.actions == 5 and session.page.mouse.click.await_count == 5
        with pytest.raises(FetchError, match="截图已失效"):
            await session.act("click", screen_id=original_screen, x=100, y=120)
        with pytest.raises(FetchError, match="超出当前截图"):
            await session.act("click", screen_id=state["screen_id"], x=float("nan"), y=120)
        state, _ = await session.act("click", screen_id=state["screen_id"], x=400, y=500, submit=True)
        with pytest.raises(FetchError, match="至少 3 秒"):
            await session.act("retry", reason="图片选择错误")
        session.attempt_submitted_at -= 4
        state, _ = await session.act("retry", reason="页面提示请重试")
        assert state["failed_attempts"] == 1 and session.attempt_submitted_at is None
        with pytest.raises(FetchError, match="先提交"):
            await session.act("retry", reason="重复反馈")
    finally:
        await session.close()


async def test_drag_releases_mouse_on_cancellation_and_invalidates_coordinates():
    session = make_session()
    try:
        state, _ = await session.observe()
        # 第一次 move 定位起点，第二次 move 模拟拖动中取消任务。
        session.page.mouse.move.side_effect = [None, asyncio.CancelledError()]
        with pytest.raises(asyncio.CancelledError):
            await session.act("drag", screen_id=state["screen_id"], x=100, y=120, to_x=300, to_y=120)
        session.page.mouse.down.assert_awaited_once()
        session.page.mouse.up.assert_awaited_once()
        assert session._screen_view is None and session.screenshot_url is None
    finally:
        await session.close()


async def test_text_verification_types_characters_then_submits_with_enter():
    session = make_session()

    class TextInput(Checkbox):
        def __init__(self, page):
            super().__init__(page)
            self.characters = []
            self.keys = []

        async def evaluate(self, script):
            return {"role": "text", "label": "验证码", "checked": False, "editable": True}

        async def click(self, **kwargs):
            assert 65 <= kwargs["delay"] <= 150

        async def type(self, text, **kwargs):
            assert 55 <= kwargs["delay"] <= 160
            self.characters.append(text)

        async def press(self, key, **kwargs):
            self.keys.append(key)
            if key == "Enter":
                self.page.html = ARTICLE_HTML

    control = TextInput(session.page)
    session.page.frames[0].checkbox = control
    try:
        state, _ = await session.observe()
        ref = state["frames"][0]["controls"][0]["ref"]
        state, result = await session.act("type", ref=ref, text="A7中4")
        assert result is None and "".join(control.characters) == "A7中4"
        assert control.keys == ["ControlOrMeta+A", "Backspace"]
        assert session.failed_attempts == 0 and session.attempt_submitted_at is None
        ref = state["frames"][0]["controls"][0]["ref"]
        _, result = await session.act("press", ref=ref, key="Enter", submit=True)
        assert result.status == 200 and "Flink" in result.text
    finally:
        await session.close()


async def test_rotation_path_passes_through_points_and_allows_adjustment():
    session = make_session()
    try:
        state, _ = await session.observe()
        state, result = await session.act(
            "drag", screen_id=state["screen_id"], x=100, y=100, to_x=200, to_y=200,
            path=[{"x": 180, "y": 110}, {"x": 220, "y": 150}], duration_ms=200, submit=False,
        )
        positions = [call.args for call in session.page.mouse.move.await_args_list]
        assert positions[0] == (100, 100) and positions[-1] == (200, 200)
        assert (180, 110) in positions and (220, 150) in positions
        session.page.mouse.up.assert_awaited_once()
        assert result is None and session.attempt_submitted_at is None
        with pytest.raises(FetchError, match="超出当前截图"):
            await session.act("drag", screen_id=state["screen_id"], x=100, y=100, to_x=200, to_y=200, path=[{"x": -1, "y": 0}])
        session.page.mouse.down.assert_awaited_once()
    finally:
        await session.close()


async def test_long_press_releases_and_observes_result():
    session = make_session()
    try:
        state, _ = await session.observe()
        session.page.mouse.up.side_effect = lambda: setattr(session.page, "html", ARTICLE_HTML)
        _, result = await session.act("hold", screen_id=state["screen_id"], x=200, y=100, duration_ms=200)
        session.page.mouse.down.assert_awaited_once()
        session.page.mouse.up.assert_awaited_once()
        assert result.status == 200 and session.attempt_submitted_at is not None
    finally:
        await session.close()


async def test_three_failed_rounds_automatically_hand_off_but_manual_cannot_skip_attempts():
    from app.fetcher.base import FetchResult

    session = make_session()
    session.fetcher.fetch_manual.return_value = FetchResult(
        session.url, session.url, 200, "text/html", ARTICLE_HTML.encode(), ARTICLE_HTML, "browser",
    )
    settings = RuntimeSettings()
    settings.fetch.manual_verify_enabled = True
    container = SimpleNamespace(settings=settings, fetcher=SimpleNamespace(profiles=MemoryDomainProfileStore()))
    ctx = SimpleNamespace(allow_manual_verify=True, run_id=1, log=lambda *args, **kwargs: None)
    ws = AgentWorkspace(task_id=1, prompt=session.url, force=False, max_sources=20)
    ws.browser_sessions[1] = (session, (session.url, "auto", "direct"))
    tools = build_agent_tools(container, ctx, ws, llm_tasks=None, writer=None)
    try:
        early = await tools.dispatch("browser_interact", '{"session_id": 1, "action": "manual"}')
        assert "先尝试" in early.content
        session.fetcher.fetch_manual.assert_not_awaited()
        for round_number in range(3):
            state, _ = await session.observe()
            await session.act("click", screen_id=state["screen_id"], x=400, y=500, submit=True)
            session.attempt_submitted_at -= 4
            outcome = await tools.dispatch("browser_interact", json.dumps({
                "session_id": 1, "action": "retry", "reason": "提交后显示选择不正确",
            }))
            if round_number < 2:
                assert json.loads(outcome.content)["failed_attempts"] == round_number + 1
                session.fetcher.fetch_manual.assert_not_awaited()
        session.fetcher.fetch_manual.assert_awaited_once()
        assert "raw_id=1" in outcome.content and session.closed
    finally:
        await ws.close_browser_sessions()


@pytest.mark.parametrize("manual_trigger,enabled", [(True, False), (False, True), (True, True)])
async def test_manual_action_obeys_task_and_settings(manual_trigger, enabled):
    from app.fetcher.base import FetchResult

    session = make_session()
    session.failed_attempts = 3
    session.fetcher.fetch_manual.return_value = FetchResult(
        session.url, session.url, 200, "text/html", ARTICLE_HTML.encode(), ARTICLE_HTML, "browser",
    )
    settings = RuntimeSettings()
    settings.fetch.manual_verify_enabled = enabled
    container = SimpleNamespace(settings=settings, fetcher=SimpleNamespace(profiles=MemoryDomainProfileStore()))
    ctx = SimpleNamespace(allow_manual_verify=manual_trigger, run_id=3, log=lambda *args, **kwargs: None)
    ws = AgentWorkspace(task_id=1, prompt=session.url, force=False, max_sources=20)
    ws.browser_sessions[1] = (session, (session.url, "auto", "direct"))
    tools = build_agent_tools(container, ctx, ws, llm_tasks=None, writer=None)
    try:
        outcome = await tools.dispatch("browser_interact", '{"session_id": 1, "action": "manual"}')
        if manual_trigger and enabled:
            assert "raw_id=1" in outcome.content and session.closed
            assert session.fetcher.fetch_manual.call_args.kwargs["proxy_mode"] == "direct"
            assert session.fetcher.fetch_manual.call_args.kwargs["run_id"] == 3
        else:
            session.fetcher.fetch_manual.assert_not_awaited()
            assert not session.closed and ws.raws == {}
    finally:
        await ws.close_browser_sessions()


async def test_browser_fetch_hands_over_page_and_workspace_releases_it(monkeypatch):
    import app.fetcher.browser_fetcher as bf_mod

    session = make_session()
    page = session.page
    page.on = lambda *args: None
    page.goto = AsyncMock(return_value=session.initial_response)
    handle = SimpleNamespace(context=SimpleNamespace(new_page=AsyncMock(return_value=page)), active_pages=0)
    fetcher = BrowserFetcher(FetchSettings(allow_private_hosts=True), ProxySettings(mode="none"))
    monkeypatch.setattr(fetcher, "_get_handle", AsyncMock(return_value=handle))
    monkeypatch.setattr(fetcher, "_settle", AsyncMock())
    monkeypatch.setattr(fetcher, "_save_cookies", AsyncMock())
    monkeypatch.setattr(bf_mod, "_CHALLENGE_WAIT_SECONDS", 0.001)
    ws = AgentWorkspace(task_id=1, prompt=page.url, force=False, max_sources=20)
    try:
        with pytest.raises(BrowserChallenge) as raised:
            await fetcher.fetch(page.url, retain_challenge=True)
        retained = raised.value.session
        ws.browser_sessions[1] = (retained, (page.url, "auto", "auto"))
        assert retained.page is page and not page.closed and handle.active_pages == 1
        await ws.close_browser_sessions()
        assert page.closed and handle.active_pages == 0
    finally:
        await ws.close_browser_sessions()
        await session.close()
