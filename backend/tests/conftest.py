from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ARTICLE_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Flink 2.0 新特性解读</title>
<meta name="author" content="张三"></head><body>
<nav>首页 | 博客 | 关于</nav>
<article><h1>Flink 2.0 新特性解读</h1>
<p>Apache Flink 2.0 是一次重大版本升级，带来了存算分离状态管理、物化表以及流批一体的进一步完善。本文将逐一介绍这些新特性的设计动机与使用方式。</p>
<h2>存算分离</h2><p>ForSt 状态后端将状态存储到远端对象存储中，使得检查点更加轻量，扩缩容速度大幅提升。这对于大状态作业尤其重要，可以显著降低运维成本。</p>
<p><img src="/img/arch.png" alt="架构图"></p>
<pre><code class="language-sql">CREATE MATERIALIZED TABLE t AS SELECT * FROM src;</code></pre>
<p>更多内容参见 <a href="/docs/next">官方文档</a>。物化表让用户可以用声明式的方式定义数据新鲜度，系统自动选择流或批的执行模式。</p>
</article><footer>版权所有</footer></body></html>"""

SPA_HTML = """<!doctype html><html><head><title>App</title>
<script src="/a.js"></script><script src="/b.js"></script><script src="/c.js"></script></head>
<body><div id="app"></div></body></html>"""

CF_HTML = """<!doctype html><html><head><title>Just a moment...</title></head>
<body><div id="challenge-platform">__cf_chl_opt</div></body></html>"""

THREAD_PAGE_1 = """<!doctype html><html><head><meta charset="utf-8"><title>长帖讨论：Agent 架构</title>
<link rel="next" href="/thread?page=2"></head><body>
<article><h2>1 楼：主贴</h2><p>这是讨论帖第一页的主贴内容，提出统一由智能体处理所有采集任务的方案。</p></article>
<article><h3>2 楼：跟帖</h3><p>第一页第二楼补充了多 article 提取的重要性。</p></article>
<nav><a href="/thread?page=2" rel="next">下一页</a></nav></body></html>"""

THREAD_PAGE_2 = """<!doctype html><html><head><meta charset="utf-8"><title>长帖讨论：Agent 架构 - 第2页</title></head><body>
<article><h3>3 楼：第二页讨论</h3><p>这是讨论帖第二页的深入回复，讨论分页抓全后的分段汇总策略。</p></article>
<article><h3>4 楼：收尾总结</h3><p>第二页第四楼给出了最终共识：不写站点专用爬虫，保持通用清晰。</p></article>
</body></html>"""

CUSTOM_JSON = '{"headline":"非标接口讨论","records_v2":[{"who":"Alice","blob":"第一条非常规字段正文，长度足够通过提取校验。"},{"who":"Bob","blob":"第二条非常规字段正文，验证模型自写转换脚本。"}]}'

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, str, bytes, dict[str, str]]] = {}
    seen_headers: list[dict[str, str]] = []

    def do_GET(self):  # noqa: N802
        _Handler.seen_headers.append({k.lower(): v for k, v in self.headers.items()})
        status, ctype, body, extra = _Handler.routes.get(
            self.path, (404, "text/plain", b"not found", {})
        )
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: ANN002
        pass


@pytest.fixture(scope="session")
def http_server():
    _Handler.routes = {
        "/article": (200, "text/html; charset=utf-8", ARTICLE_HTML.encode(), {}),
        "/thread?page=1": (200, "text/html; charset=utf-8", THREAD_PAGE_1.encode(), {}),
        "/thread?page=2": (200, "text/html; charset=utf-8", THREAD_PAGE_2.encode(), {}),
        "/custom.json": (200, "application/json; charset=utf-8", CUSTOM_JSON.encode(), {}),
        "/spa": (200, "text/html; charset=utf-8", SPA_HTML.encode(), {}),
        "/cf": (403, "text/html", CF_HTML.encode(), {"cf-mitigated": "challenge"}),
        "/img/arch.png": (200, "image/png", PNG, {}),
        "/redirect": (302, "text/plain", b"", {"Location": "/article"}),
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", _Handler
    server.shutdown()
