from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.events import EventBus
from app.core.net import resolve_proxy
from app.core.runtime_settings import FetchSettings, ProxySettings
from app.fetcher.base import FetchError, FetchResult, MemoryDomainProfileStore
from app.fetcher.browser_fetcher import BrowserFetcher, _BrowserHandle
from app.fetcher.detect import detect
from app.fetcher.http_fetcher import HttpFetcher
from app.fetcher.manual_verify import ManualVerifyBroker
from app.fetcher.strategy import FetchStrategy
from tests.conftest import ARTICLE_HTML, CF_HTML, SPA_HTML


def test_detect_variants():
    assert detect(200, {}, ARTICLE_HTML) == "ok"
    assert detect(200, {}, SPA_HTML) == "js_required"
    assert detect(403, {"cf-mitigated": "challenge"}, CF_HTML) == "challenge"
    assert detect(200, {}, CF_HTML) == "challenge"
    assert detect(403, {}, '<html><head><meta id="zh-zse-ck" content="x"></head></html>') == "challenge"
    assert detect(403, {}, "<html><body>Forbidden</body></html>") == "blocked"
    assert detect(404, {}, "") == "not_found"
    assert detect(200, {}, "{}", "application/json") == "ok"


def test_detect_requires_verification_page_evidence():
    assert detect(200, {}, '<title>安全验证技术概览</title><article>这里介绍 CAPTCHA 和 Turnstile。</article>') == "ok"
    assert detect(200, {}, '<title>联系我们</title><form><div class="cf-turnstile"></div></form>') == "ok"
    assert detect(200, {}, '{"topic": "captcha"}', "application/json") == "ok"
    assert detect(200, {}, '<h1>Verify you are human</h1><div class="g-recaptcha"></div>') == "challenge"


def test_resolve_proxy_and_bypass():
    ps = ProxySettings(mode="custom", url="http://127.0.0.1:10808")
    assert resolve_proxy(ps, "https://flink.apache.org/") == "http://127.0.0.1:10808"
    assert resolve_proxy(ps, "https://zhuanlan.zhihu.com/p/1") is None
    assert resolve_proxy(ps, "https://juejin.cn/post/1") is None
    assert resolve_proxy(ps, "https://flink.apache.org/", "direct") is None
    assert resolve_proxy(ps, "https://zhuanlan.zhihu.com/p/1", "proxy") == "http://127.0.0.1:10808"
    assert resolve_proxy(ps, "http://127.0.0.1:8600/x", "proxy") is None


async def test_http_fetcher_real_server(http_server):
    base, handler = http_server
    fetcher = HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings())
    try:
        res = await fetcher.fetch(base + "/redirect")
        assert res.status == 200
        assert res.final_url.endswith("/article")
        assert "Flink 2.0" in res.text
        headers = handler.seen_headers[-1]
        # 真实 Chrome 指纹头 + 自定义语言
        assert "Chrome/" in headers["user-agent"]
        assert headers["accept-language"].startswith("zh-CN")
        assert headers["sec-fetch-mode"] == "navigate"
        asset = await fetcher.fetch_asset(base + "/img/arch.png", referer=base + "/article")
        assert asset.content.startswith(b"\x89PNG")
        assert handler.seen_headers[-1]["sec-fetch-dest"] == "image"
        assert handler.seen_headers[-1]["referer"] == base + "/article"
    finally:
        await fetcher.close()


class FakeBrowser:
    def __init__(self, *, challenged: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.manual_calls: list[tuple[str, str, int | None]] = []
        self.challenged = challenged

    async def fetch(self, url, *, referer=None, proxy_mode="auto"):
        self.calls.append((url, proxy_mode))
        if self.challenged:
            return FetchResult(url, url, 403, "text/html", CF_HTML.encode(), CF_HTML, "browser")
        return FetchResult(url, url, 200, "text/html", ARTICLE_HTML.encode(), ARTICLE_HTML, "browser")

    async def fetch_manual(self, url, *, referer=None, proxy_mode="auto", run_id=None, on_event=None):
        self.manual_calls.append((url, proxy_mode, run_id))
        self.challenged = False
        return FetchResult(url, url, 200, "text/html", ARTICLE_HTML.encode(), ARTICLE_HTML, "browser")

    async def close(self):
        pass


async def test_strategy_escalates_and_remembers(http_server):
    base, _ = http_server
    profiles = MemoryDomainProfileStore()
    browser = FakeBrowser()
    strategy = FetchStrategy(HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings()), browser, profiles)
    try:
        ok = await strategy.fetch(base + "/article")
        assert ok.engine == "http" and not browser.calls

        spa = await strategy.fetch(base + "/spa")
        assert spa.engine == "browser" and browser.calls == [(base + "/spa", "auto")]
        assert profiles.engines["127.0.0.1"] == "browser"

        # 域名已标记浏览器优先 → 直接走浏览器
        again = await strategy.fetch(base + "/article")
        assert again.engine == "browser" and len(browser.calls) == 2
    finally:
        await strategy.close()


async def test_strategy_http_only_mode_raises(http_server):
    base, _ = http_server
    strategy = FetchStrategy(HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings()), FakeBrowser())
    try:
        with pytest.raises(FetchError) as exc:
            await strategy.fetch(base + "/cf", mode="http")
        assert exc.value.code == "challenge"
        with pytest.raises(FetchError):
            await strategy.fetch(base + "/missing")
    finally:
        await strategy.close()


async def test_strategy_challenge_skips_when_non_interactive(http_server):
    """浏览器仍停在验证页时，非交互模式跳过该链接。"""
    base, _ = http_server
    browser = FakeBrowser(challenged=True)
    strategy = FetchStrategy(HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings()), browser)
    try:
        with pytest.raises(FetchError) as exc:
            await strategy.fetch(base + "/cf", allow_manual_verify=False)
        assert exc.value.code == "challenge" and browser.calls == [(base + "/cf", "auto")]
        assert not browser.manual_calls
    finally:
        await strategy.close()


async def test_strategy_challenge_escalates_to_manual_and_reuses_cookies(http_server):
    """手动任务遇到验证页转交人工验证，并记住域名偏好与复用会话 Cookie。"""
    base, _ = http_server
    profiles = MemoryDomainProfileStore()
    browser = FakeBrowser(challenged=True)
    strategy = FetchStrategy(HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings()), browser, profiles)
    try:
        res = await strategy.fetch(base + "/cf", allow_manual_verify=True, run_id=42)
        assert res.engine == "browser" and res.status == 200
        assert browser.calls == [(base + "/cf", "auto")]
        assert browser.manual_calls == [(base + "/cf", "auto", 42)]
        assert profiles.engines["127.0.0.1"] == "browser"

        # 已有 Cookie 且未记为 browser 的域名也会优先尝试复用浏览器会话
        fresh_profiles = MemoryDomainProfileStore()
        strategy2 = FetchStrategy(HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings()), browser, fresh_profiles)
        res2 = await strategy2.fetch(base + "/cf", allow_manual_verify=True, run_id=43)
        assert res2.engine == "browser" and len(browser.calls) == 2 and len(browser.manual_calls) == 1
    finally:
        await strategy.close()


async def test_manual_verify_broker_lifecycle():
    bus = EventBus()
    broker = ManualVerifyBroker(bus)
    async with bus.subscribe() as queue:
        pending = broker.create("https://example.com/post", run_id=7, timeout_seconds=10)
        assert len(broker.list_pending()) == 1
        ev1 = await asyncio.wait_for(queue.get(), timeout=1)
        assert ev1["type"] == "verify_required" and ev1["id"] == pending.id and ev1["domain"] == "example.com"

        waiter = asyncio.create_task(broker.wait(pending))
        await asyncio.sleep(0.02)
        assert broker.resolve(pending.id, "continue") is True
        assert await waiter == "continue"
        assert broker.list_pending() == []
        ev2 = await asyncio.wait_for(queue.get(), timeout=1)
        assert ev2["type"] == "verify_resolved" and ev2["decision"] == "continue"

        # 窗口关闭触发退出
        p2 = broker.create("https://example.com/2", run_id=8, timeout_seconds=10)
        closed = asyncio.Event()
        waiter2 = asyncio.create_task(broker.wait(p2, on_window_closed=closed))
        await asyncio.sleep(0.02)
        closed.set()
        assert await waiter2 == "window_closed"
        broker.cleanup(p2.id)

        # 按任务取消
        p3 = broker.create("https://example.com/3", run_id=9, timeout_seconds=10)
        waiter3 = asyncio.create_task(broker.wait(p3))
        await asyncio.sleep(0.02)
        broker.cancel_by_run(9)
        assert await waiter3 == "cancel"

        # 超时
        p4 = broker.create("https://example.com/4", run_id=10, timeout_seconds=1)
        p4.timeout_seconds = 0.05  # type: ignore[assignment]
        assert await broker.wait(p4) == "timeout"
        broker.cleanup(p4.id)


async def test_browser_fetcher_manual_retry_inpage_solve_and_cookies(monkeypatch):
    """验证页未通过时提示重试；页内解锁（无主文档导航）时成功提取并保留会话 Cookie。"""
    import app.fetcher.browser_fetcher as bf_mod

    monkeypatch.setattr(bf_mod, "_has_display", lambda: True)

    class _FakeResp:
        def __init__(self, status: int, headers: dict[str, str]) -> None:
            self.status = status
            self._headers = headers

        async def all_headers(self) -> dict[str, str]:
            return dict(self._headers)

    class _FakePage:
        def __init__(self, html_box: list[str]) -> None:
            self.url = "https://protected.example.com/post"
            self.main_frame = object()
            self._html = html_box
            self._closed = False
            self._listeners: dict[str, list] = {}

        def on(self, event: str, fn) -> None:
            self._listeners.setdefault(event, []).append(fn)

        def is_closed(self) -> bool:
            return self._closed

        async def goto(self, url, *, referer=None, timeout=None, wait_until=None):
            self.url = url
            return _FakeResp(403, {"content-type": "text/html", "cf-mitigated": "challenge"})

        async def wait_for_load_state(self, state, timeout=None):
            pass

        async def evaluate(self, script):
            if "innerText.length" in script:
                return len(self._html[0])
            return None

        async def content(self) -> str:
            return self._html[0]

        async def close(self) -> None:
            self._closed = True
            for fn in self._listeners.get("close", ()):
                fn()

    class _FakeContext:
        def __init__(self, html_box: list[str], cookies: list[dict]) -> None:
            self._html = html_box
            self._cookies = cookies
            self._listeners: dict[str, list] = {}
            self.closed = False

        def on(self, event: str, fn) -> None:
            self._listeners.setdefault(event, []).append(fn)

        async def new_page(self):
            return _FakePage(self._html)

        async def cookies(self):
            return list(self._cookies)

        async def add_cookies(self, items):
            self._cookies.extend(items)

        async def close(self):
            self.closed = True
            for fn in self._listeners.get("close", ()):
                fn()

    class _FakeBrowser:
        def is_connected(self) -> bool:
            return True

    class _FakeManager:
        def __init__(self) -> None:
            self.exited = False

        async def __aexit__(self, *args):
            self.exited = True

    html_box = [CF_HTML]
    cookie_box: list[dict] = []
    manager = _FakeManager()
    ctx = _FakeContext(html_box, cookie_box)
    bus = EventBus()
    broker = ManualVerifyBroker(bus)
    fetcher = BrowserFetcher(FetchSettings(browser_headless=True), ProxySettings(mode="none"), verify_broker=broker)

    async def fake_launch(proxy, *, headless=None):
        assert headless is False
        return _BrowserHandle(manager, _FakeBrowser(), ctx)

    monkeypatch.setattr(fetcher, "_launch", fake_launch)

    async with bus.subscribe() as q:
        task = asyncio.create_task(fetcher.fetch_manual("https://protected.example.com/post", run_id=77))
        ev1 = await asyncio.wait_for(q.get(), timeout=3)
        assert ev1["type"] == "verify_required" and ev1["hint"] is None
        # 第一次未完成验证即点击继续 → 应收到重试提示
        broker.resolve(ev1["id"], "continue")
        while True:
            ev2 = await asyncio.wait_for(q.get(), timeout=5)
            if ev2["type"] == "verify_required":
                break
        assert ev2["hint"] and "仍在验证状态" in ev2["hint"]
        # 模拟页内 XHR 解锁，不触发整页跳转，同时写入验证 Cookie
        html_box[0] = ARTICLE_HTML
        cookie_box.append({"name": "cf_clearance", "value": "ok", "domain": ".protected.example.com", "path": "/"})
        broker.resolve(ev2["id"], "continue")
        res = await asyncio.wait_for(task, timeout=5)

    assert res.status == 200 and res.engine == "browser" and "Flink 2.0" in res.text
    assert fetcher.has_cookies("https://protected.example.com/post") is True
    assert ctx.closed and manager.exited
    assert broker.list_pending() == []


class _ProxyVsDirectHttp:
    """模拟「走代理返回 403，直连返回 200」的国内站点。"""

    def __init__(self) -> None:
        self.fetch_settings = FetchSettings()
        self.calls: list[str] = []

    def resolve(self, url: str, proxy_mode: str = "auto") -> str | None:
        return None if proxy_mode == "direct" else "http://127.0.0.1:10808"

    async def fetch(self, url: str, *, referer=None, proxy_mode="auto", timeout_seconds=None):
        self.calls.append(proxy_mode)
        if proxy_mode != "direct":
            return FetchResult(url, url, 403, "text/html", b"Forbidden", "<html><body>Forbidden</body></html>", "http")
        return FetchResult(url, url, 200, "text/html", ARTICLE_HTML.encode(), ARTICLE_HTML, "http")

    async def fetch_asset(self, url: str, *, referer=None, proxy_mode="auto"):
        self.calls.append(f"asset:{proxy_mode}")
        return None

    async def close(self):
        pass


async def test_strategy_proxy_blocked_falls_back_to_direct():
    http = _ProxyVsDirectHttp()
    profiles = MemoryDomainProfileStore()
    browser = FakeBrowser()
    strategy = FetchStrategy(http, browser, profiles)
    try:
        res = await strategy.fetch("https://domestic.example.com/post/1")
        assert res.status == 200 and not browser.calls
        assert http.calls == ["auto", "direct"]
        assert "domestic.example.com" in profiles.direct

        # 下次同域名直接走直连，不再经过代理碰壁
        res2 = await strategy.fetch("https://domestic.example.com/post/2")
        assert res2.status == 200
        assert http.calls == ["auto", "direct", "direct"]

        await strategy.fetch_asset("https://domestic.example.com/a.png")
        assert http.calls[-1] == "asset:direct"
    finally:
        await strategy.close()


async def test_http_fetcher_ignores_env_proxy(http_server, monkeypatch):
    """trust_env=False：即使环境里设了坏代理，直连请求也不会被拦截。"""
    base, _ = http_server
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    fetcher = HttpFetcher(FetchSettings(allow_private_hosts=True), ProxySettings(mode="none"))
    try:
        res = await fetcher.fetch(base + "/article")
        assert res.status == 200
    finally:
        await fetcher.close()


async def test_strategy_challenge_with_cookies_remembers_browser():
    """HTTP 遭遇 challenge 且复用浏览器 Cookie 成功后，应重新标记域名偏好 browser，避免后续重复先撞 HTTP。"""

    class _ChallengeHttp:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def resolve(self, url: str, proxy_mode: str = "auto"):
            return None

        async def fetch(self, url: str, *, referer=None, proxy_mode="auto", timeout_seconds=None):
            self.calls.append(url)
            return FetchResult(url, url, 403, "text/html", CF_HTML.encode(), CF_HTML, "http", {"cf-mitigated": "challenge"})

        async def close(self):
            pass

    http = _ChallengeHttp()
    browser = FakeBrowser()
    profiles = MemoryDomainProfileStore()
    strategy = FetchStrategy(http, browser, profiles)
    try:
        r1 = await strategy.fetch("https://cf.example.com/p1")
        assert r1.engine == "browser" and not browser.manual_calls
        assert len(http.calls) == 1
        assert await profiles.preferred_engine("cf.example.com") == "browser"

        r2 = await strategy.fetch("https://cf.example.com/p2")
        assert r2.engine == "browser"
        assert len(http.calls) == 1
    finally:
        await strategy.close()


async def test_browser_fetcher_uses_raw_body_for_json(monkeypatch):
    """浏览器抓取 application/json 时直接读取原始 response.body()，跳过 Firefox JSON Viewer HTML 壳。"""
    from app.fetcher.browser_fetcher import BrowserFetcher, _BrowserHandle

    raw_json = b'{"title": "raw-api", "items": [1, 2, 3]}'

    class _JsonResp:
        status = 200

        async def all_headers(self):
            return {"content-type": "application/json; charset=utf-8"}

        async def body(self):
            return raw_json

    class _JsonPage:
        url = "https://api.example.com/topic.json"

        def on(self, event, handler):
            pass

        async def goto(self, url, **kwargs):
            return _JsonResp()

        async def content(self):
            return "<html><body><div id='json-viewer'>wrapped</div></body></html>"

        async def close(self):
            pass

    class _Ctx:
        async def new_page(self):
            return _JsonPage()

        async def cookies(self):
            return []

        async def close(self):
            pass

    class _Browser:
        def is_connected(self):
            return True

    class _Mgr:
        async def __aexit__(self, *args):
            pass

    fetcher = BrowserFetcher(FetchSettings(browser_headless=True), ProxySettings(mode="none"))

    async def fake_launch(proxy, *, headless=None):
        return _BrowserHandle(_Mgr(), _Browser(), _Ctx())

    monkeypatch.setattr(fetcher, "_launch", fake_launch)
    res = await fetcher.fetch("https://api.example.com/topic.json")
    assert res.body == raw_json
    assert res.text == raw_json.decode("utf-8")
    assert "json-viewer" not in res.text


@pytest.mark.parametrize("main_frame_navigation", [True, False])
async def test_browser_waits_for_verification_page_to_load(monkeypatch, main_frame_navigation):
    import app.fetcher.browser_fetcher as bf_mod

    start_url = "https://protected.example.com/start"
    article_url = "https://protected.example.com/article"

    class Response:
        def __init__(self, url, status, frame):
            self.url = url
            self.status = status
            self.frame = frame
            self.request = SimpleNamespace(is_navigation_request=lambda: True)

        async def all_headers(self):
            headers = {"content-type": "text/html"}
            if self.status == 403:
                headers["cf-mitigated"] = "challenge"
            return headers

        async def text(self):
            return ARTICLE_HTML if self.status == 200 else CF_HTML

    class Page:
        url = start_url
        main_frame = object()
        html = CF_HTML
        reads = 0
        closed = False

        def on(self, event, handler):
            assert event == "response"
            self.on_response = handler

        async def goto(self, url, **kwargs):
            return Response(url, 403, self.main_frame)

        async def content(self):
            self.reads += 1
            if self.reads == 1:
                asyncio.get_running_loop().call_soon(self.complete_navigation)
            return self.html

        def complete_navigation(self):
            frame = self.main_frame if main_frame_navigation else object()
            self.on_response(Response(article_url, 200, frame))
            if main_frame_navigation:
                self.url = article_url
                self.html = ARTICLE_HTML

        async def close(self):
            self.closed = True

    page = Page()
    fetcher = BrowserFetcher(FetchSettings(allow_private_hosts=True), ProxySettings(mode="none"))
    scrolled = []

    async def new_page():
        return page

    async def cookies():
        return []

    async def get_handle(proxy):
        return SimpleNamespace(context=SimpleNamespace(new_page=new_page, cookies=cookies), active_pages=0)

    async def settle(_page):
        pass

    async def scroll(_page):
        scrolled.append(True)

    monkeypatch.setattr(bf_mod, "_CHALLENGE_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(bf_mod, "_CHALLENGE_POLL_SECONDS", 0.005)
    monkeypatch.setattr(fetcher, "_get_handle", get_handle)
    monkeypatch.setattr(fetcher, "_settle", settle)
    monkeypatch.setattr(fetcher, "_auto_scroll", scroll)

    result = await fetcher.fetch(start_url)
    assert page.closed and page.reads >= 2
    if main_frame_navigation:
        assert (result.status, result.final_url, result.text) == (200, article_url, ARTICLE_HTML)
        assert "cf-mitigated" not in result.headers and scrolled == [True]
    else:
        assert (result.status, result.final_url, result.text) == (403, start_url, CF_HTML)
        assert result.headers["cf-mitigated"] == "challenge" and not scrolled


def test_validate_public_url_blocks_ssrf_targets():
    """SSRF 校验：拦截回环、私网、云元数据、IPv4-mapped IPv6、单标签容器主机名、非 HTTP 协议及解析到私网的域名。"""
    from app.core.net import SSRFBlockedError, validate_public_url

    blocked_urls = [
        "http://127.0.0.1:8600/api/documents",
        "http://localhost:8600/api/health",
        "http://[::1]:8600/",
        "http://[::ffff:127.0.0.1]:8600/",
        "http://0.0.0.0:8600/",
        "http://10.11.12.13:10818/",
        "http://172.19.0.2:7863/v1/models",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://llm-gateway:7863/v1/models",
        "http://transform-runner:8601/run",
        "http://service.internal/secret",
        "http://printer.local/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
    ]
    for u in blocked_urls:
        with pytest.raises(SSRFBlockedError, match=r".+"):
            validate_public_url(u)

    # DNS 解析结果落入私网/回环时也必须拦截
    with pytest.raises(SSRFBlockedError):
        validate_public_url("https://rebind.example.com/p", resolver=lambda h: ["127.0.0.1"])
    with pytest.raises(SSRFBlockedError):
        validate_public_url("https://mixed.example.com/p", resolver=lambda h: ["93.184.216.34", "172.19.0.3"])

    # 公网 IP 与公网域名放行
    validate_public_url("https://1.1.1.1/")
    validate_public_url("https://example.com/article", resolver=lambda h: ["93.184.216.34"])

    # 显式 allow_private=True（本地测试用）允许回环，但仍禁止非 http(s) 协议
    validate_public_url("http://127.0.0.1:8600/article", allow_private=True)
    with pytest.raises(SSRFBlockedError):
        validate_public_url("file:///etc/passwd", allow_private=True)


async def test_http_fetcher_blocks_ssrf_direct_proxy_and_redirect(http_server, monkeypatch):
    """默认 allow_private_hosts=False 时，HTTP 抓取、资源下载、代理模式与 302 跳转内网均被拦截。"""
    import app.fetcher.http_fetcher as hf_mod

    base, _ = http_server
    fetcher = HttpFetcher(FetchSettings(), ProxySettings(mode="custom", url="http://127.0.0.1:10808"))
    try:
        with pytest.raises(FetchError) as exc1:
            await fetcher.fetch(base + "/article", proxy_mode="proxy")
        assert exc1.value.code == "ssrf_blocked"

        with pytest.raises(FetchError) as exc2:
            await fetcher.fetch("http://llm-gateway:7863/v1/models", proxy_mode="auto")
        assert exc2.value.code == "ssrf_blocked"

        with pytest.raises(FetchError) as exc3:
            await fetcher.fetch_asset(base + "/img/arch.png")
        assert exc3.value.code == "ssrf_blocked"

        # 模拟公网页面返回 302 重定向到内网目标，必须在发起第二跳前拦截
        class _RedirectResp:
            status_code = 302
            headers = {"location": "http://127.0.0.1:8600/api/documents"}
            content = b""
            url = "https://public.example.com/jump"

        calls: list[str] = []

        class _FakeSession:
            async def get(self, url, **kwargs):
                calls.append(url)
                assert kwargs.get("allow_redirects") is False
                return _RedirectResp()

            async def close(self):
                pass

        monkeypatch.setattr(fetcher, "_get_session", lambda: _FakeSession())
        async def _fake_validate(u: str, *, allow_private: bool = False):
            from app.core.net import validate_public_url
            validate_public_url(u, allow_private=allow_private, resolver=lambda h: ["93.184.216.34"])

        monkeypatch.setattr(hf_mod, "async_validate_public_url", _fake_validate)
        with pytest.raises(FetchError) as exc4:
            await fetcher.fetch("https://public.example.com/jump")
        assert exc4.value.code == "ssrf_blocked"
        assert calls == ["https://public.example.com/jump"]
    finally:
        await fetcher.close()


async def test_browser_fetcher_blocks_ssrf_initial_and_subresource_route(monkeypatch):
    """BrowserFetcher 入口拒绝内网 URL，并通过 page.route 拦死页面内发起的内网子请求/跳转。"""
    import app.fetcher.browser_fetcher as bf_mod

    launched = False
    fetcher = BrowserFetcher(FetchSettings(browser_headless=True), ProxySettings(mode="none"))

    async def _fail_launch(*args, **kwargs):
        nonlocal launched
        launched = True
        raise AssertionError("SSRF URL 不应启动浏览器")

    monkeypatch.setattr(fetcher, "_launch", _fail_launch)
    with pytest.raises(FetchError) as exc:
        await fetcher.fetch("http://127.0.0.1:8600/api/documents")
    assert exc.value.code == "ssrf_blocked" and not launched

    # 验证 route 拦截器行为：阻断内网与 file://，放行公网与 data:
    captured_handler = {}

    class _RoutePage:
        url = "https://public.example.com/page"

        def on(self, event, handler):
            pass

        async def route(self, pattern, handler):
            captured_handler["fn"] = handler

        async def goto(self, url, **kwargs):
            class _R:
                status = 200
                async def all_headers(self):
                    return {"content-type": "text/html; charset=utf-8"}
                async def text(self):
                    return ARTICLE_HTML
            return _R()

        async def wait_for_load_state(self, *args, **kwargs):
            pass

        async def evaluate(self, script):
            return 200 if "innerText" in script else None

        async def content(self):
            return ARTICLE_HTML

        async def close(self):
            pass

    class _Ctx:
        async def new_page(self):
            return _RoutePage()
        async def cookies(self):
            return []
        async def close(self):
            pass

    class _Browser:
        def is_connected(self):
            return True

    class _Mgr:
        async def __aexit__(self, *args):
            pass

    async def _fake_validate(u: str, *, allow_private: bool = False):
        from app.core.net import validate_public_url
        validate_public_url(u, allow_private=allow_private, resolver=lambda h: ["93.184.216.34"])

    monkeypatch.setattr(bf_mod, "async_validate_public_url", _fake_validate)
    async def _fake_launch(proxy, *, headless=None):
        return _BrowserHandle(_Mgr(), _Browser(), _Ctx())
    monkeypatch.setattr(fetcher, "_launch", _fake_launch)

    await fetcher.fetch("https://public.example.com/page")
    assert "fn" in captured_handler

    class _FakeRoute:
        def __init__(self, req_url: str) -> None:
            self.request = type("Req", (), {"url": req_url})()
            self.action: str | None = None

        async def abort(self, reason: str = "failed"):
            self.action = f"abort:{reason}"

        async def continue_(self):
            self.action = "continue"

    r_internal = _FakeRoute("http://llm-gateway:7863/v1/models")
    r_loopback = _FakeRoute("http://127.0.0.1:8600/api/documents")
    r_file = _FakeRoute("file:///etc/passwd")
    r_public = _FakeRoute("https://cdn.example.com/app.js")
    r_data = _FakeRoute("data:image/png;base64,AAAA")
    for r in (r_internal, r_loopback, r_file, r_public, r_data):
        await captured_handler["fn"](r)
    assert r_internal.action and r_internal.action.startswith("abort:")
    assert r_loopback.action and r_loopback.action.startswith("abort:")
    assert r_file.action and r_file.action.startswith("abort:")
    assert r_public.action == "continue"
    assert r_data.action == "continue"
