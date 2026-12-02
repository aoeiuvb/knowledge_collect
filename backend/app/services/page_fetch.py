"""通用网页抓取与正文提取辅助函数。"""

from __future__ import annotations

import asyncio
import re

from app.core.container import Container
from app.extractor.html_to_markdown import Extracted, extract
from app.extractor.json_to_markdown import extract_json_content
from app.fetcher.base import FetchResult
from app.services.run_context import CollectError, RunContext

MIN_TEXT_LENGTH = 50


def add_base_href(html: str, url: str) -> str:
    """HTML 快照注入 <base>，离线查看时相对资源仍可解析。"""
    if re.search(r"<base\s", html[:5000], re.I):
        return html
    tag = f'<base href="{url}">'
    m = re.search(r"<head[^>]*>", html, re.I)
    return html[: m.end()] + tag + html[m.end() :] if m else tag + html


def extract_page(res: FetchResult) -> Extracted:
    mime = res.content_type.split(";", 1)[0].strip().lower()
    if mime == "application/json" or mime.endswith("+json"):
        return extract_json_content(res.text, res.final_url)
    if mime in ("text/plain", "text/markdown", "text/x-markdown"):
        first = next((line.strip("# ").strip() for line in res.text.splitlines() if line.strip()), res.final_url)
        return Extracted(title=first[:120], markdown=res.text, method="plain")
    if mime and "html" not in mime and "xml" not in mime:
        raise CollectError(f"暂不支持的内容类型：{mime}")
    return extract(res.text, res.final_url)


async def fetch_and_extract(
    c: Container, ctx: RunContext, url: str, mode: str = "auto", proxy_mode: str = "auto"
) -> tuple[FetchResult, Extracted]:
    res = await c.fetcher.fetch(
        url,
        mode=mode,
        proxy_mode=proxy_mode,
        on_event=ctx.log,
        allow_manual_verify=ctx.allow_manual_verify and c.settings.fetch.manual_verify_enabled,
        run_id=ctx.run_id,
    )
    ctx.log(f"抓取完成：{res.engine} · HTTP {res.status} · {len(res.body) // 1024} KB · {res.elapsed_ms} ms")
    ext = await asyncio.to_thread(extract_page, res)
    if ext.text_length < MIN_TEXT_LENGTH:
        raise CollectError("未能提取到有效正文（页面可能需要登录或内容为空）")
    page_hint = f"，发现分页 {len(ext.pagination)} 个" if ext.pagination else ""
    ctx.log(f"正文提取（{ext.method}）：{ext.text_length} 字，图片 {len(ext.images)} 张{page_hint}")
    return res, ext
