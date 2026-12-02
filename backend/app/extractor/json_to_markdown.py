"""通用 JSON 内容提取与格式化：将结构化内容 JSON 转为可读 Markdown、独立 HTML 快照与分页线索。

不针对任何特定网站硬编码，而是按常见内容 API 的通用字段语义进行识别：
- 记录/讨论流（posts / comments / items / replies / messages / entries / children 等）
- 单篇结构化文档（顶层含正文字段）
- 纯数据 JSON（使用缩进代码块格式化）
"""

from __future__ import annotations

import html
import json
import math
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from app.extractor.html_to_markdown import Extracted, _Converter, _NOISE_TAGS, absolutize_links, find_images

_TITLE_KEYS = ("title", "name", "subject", "headline")
_LIST_KEYS = ("posts", "comments", "items", "replies", "messages", "entries", "articles", "results", "children", "records", "data")
_HTML_BODY_KEYS = ("cooked", "body_html", "content_html", "html", "rendered", "content_rendered")
_TEXT_BODY_KEYS = ("raw", "markdown", "body_markdown", "selftext", "body", "content", "text", "message", "description")
_INDEX_KEYS = ("post_number", "floor", "index", "number", "position")
_TIME_KEYS = ("created_at", "published_at", "updated_at", "date", "created", "timestamp")
_NEXT_URL_KEYS = ("next", "next_url", "next_page_url", "more_posts_url")
_TOTAL_COUNT_KEYS = ("posts_count", "total_count", "total_items", "total", "count")
_TOTAL_PAGE_KEYS = ("total_pages", "num_pages", "page_count", "last_page")
_STREAM_KEYS = ("stream", "all_ids", "item_ids", "post_ids")

_SNAPSHOT_CSS = """
:root { color-scheme: light dark; --bg: #ffffff; --surface: #f8fafc; --text: #1e293b; --muted: #64748b; --border: #e2e8f0; --accent: #2563eb; --code-bg: #f1f5f9; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #0f172a; --surface: #1e293b; --text: #e2e8f0; --muted: #94a3b8; --border: #334155; --accent: #60a5fa; --code-bg: #0b1220; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.75 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans CJK SC", sans-serif; }
.kc-wrap { max-width: 880px; margin: 0 auto; padding: 28px 20px 64px; }
.kc-doc-head { padding-bottom: 16px; margin-bottom: 24px; border-bottom: 1px solid var(--border); }
.kc-doc-head h1 { margin: 0 0 8px; font-size: 24px; line-height: 1.35; }
.kc-doc-meta { font-size: 13px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 12px; }
.kc-doc-meta a { color: var(--accent); text-decoration: none; word-break: break-all; }
.kc-entry { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px 20px; margin-bottom: 16px; }
.kc-entry-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; font-size: 13px; color: var(--muted); padding-bottom: 10px; margin-bottom: 12px; border-bottom: 1px dashed var(--border); }
.kc-entry-num { font-weight: 700; color: var(--accent); }
.kc-entry-author { font-weight: 600; color: var(--text); }
.kc-entry-body > :first-child { margin-top: 0; }
.kc-entry-body > :last-child { margin-bottom: 0; }
.kc-entry-body img { max-width: 100%; height: auto; border-radius: 6px; }
.kc-entry-body img.emoji { width: 20px; height: 20px; vertical-align: -0.25em; border-radius: 0; }
.kc-entry-body pre { overflow: auto; padding: 12px 14px; border-radius: 8px; background: var(--code-bg); border: 1px solid var(--border); font-size: 13px; line-height: 1.55; }
.kc-entry-body code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.92em; background: var(--code-bg); padding: 1px 5px; border-radius: 4px; }
.kc-entry-body pre code { background: transparent; padding: 0; }
.kc-entry-body blockquote { margin: 10px 0; padding: 8px 14px; border-left: 3px solid var(--accent); background: rgba(37, 99, 235, 0.06); border-radius: 0 8px 8px 0; }
.kc-entry-body table { width: 100%; border-collapse: collapse; margin: 12px 0; }
.kc-entry-body th, .kc-entry-body td { border: 1px solid var(--border); padding: 6px 10px; text-align: left; }
.kc-page-sep { margin: 28px 0 18px; padding: 6px 12px; border-radius: 8px; background: var(--code-bg); color: var(--muted); font-size: 12.5px; }
""".strip()


def render_snapshot_html(
    title: str,
    source_url: str,
    body_html: str,
    *,
    fetched_at: str | None = None,
    base_href: str | None = None,
) -> str:
    """将正文/楼层 HTML 片段包装为独立、可读、无脚本依赖的 HTML5 快照。"""
    esc_title = html.escape(title or source_url)
    esc_url = html.escape(source_url)
    base_tag = f'<base href="{html.escape(base_href)}">\n  ' if base_href else ""
    meta_parts = [f'来源：<a href="{esc_url}" target="_blank" rel="noreferrer">{esc_url}</a>']
    if fetched_at:
        meta_parts.append(f"抓取：{html.escape(fetched_at[:19].replace('T', ' '))}")
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  {base_tag}<title>{esc_title}</title>\n"
        f"  <style>\n{_SNAPSHOT_CSS}\n  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <main class="kc-wrap">\n'
        '    <header class="kc-doc-head">\n'
        f"      <h1>{esc_title}</h1>\n"
        f'      <div class="kc-doc-meta">{" · ".join(meta_parts)}</div>\n'
        "    </header>\n"
        f'    <div class="kc-content">\n{body_html}\n    </div>\n'
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


def localize_html_images(html_text: str, url_map: dict[str, str], *, path_prefix: str = "") -> str:
    """将 HTML 快照中的已本地化图片 URL 替换为本地相对路径。"""
    if not html_text or not url_map:
        return html_text
    out = html_text
    for orig_url, rel_path in url_map.items():
        target = f"{path_prefix}{rel_path}" if path_prefix else rel_path
        out = out.replace(orig_url, target)
        escaped = html.escape(orig_url, quote=True)
        if escaped != orig_url:
            out = out.replace(escaped, target)
    return out


def _clean_html_fragment(fragment: str, base_url: str) -> tuple[str, str]:
    """清理 HTML 片段、绝对化链接/图片，返回 (markdown, clean_html)。"""
    soup = BeautifulSoup(fragment, "lxml")
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    for img in soup.find_all("img"):
        for attr in ("data-src", "data-original", "data-lazy-src", "data-actualsrc"):
            if img.get(attr) and (not img.get("src") or str(img.get("src")).startswith("data:")):
                img["src"] = img[attr]
                break
        if img.get("src"):
            src = str(img["src"]).strip()
            if src and not src.startswith(("data:", "http://", "https://")):
                img["src"] = urljoin(base_url, src)
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if href and not href.startswith(("#", "javascript:", "mailto:", "data:", "http://", "https://")):
            a["href"] = urljoin(base_url, href)

    root = soup.body or soup
    md = _Converter(heading_style="ATX", bullets="-", strip=["span"]).convert_soup(root)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    md = absolutize_links(md, base_url)
    clean_html = "".join(str(child) for child in root.contents).strip()
    return md, clean_html


def _plain_to_html(text: str) -> str:
    blocks = [b.strip() for b in re.split(r"\n{2,}", text.strip()) if b.strip()]
    if not blocks:
        return ""
    return "\n".join(f"<p>{html.escape(b).replace(chr(10), '<br>')}</p>" for b in blocks)


def _format_time(val: Any) -> str:
    if not val:
        return ""
    text = str(val).strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})", text)
    return f"{m.group(1)} {m.group(2)}" if m else text[:24]


def _extract_author(item: dict[str, Any]) -> str:
    name = item.get("name") or item.get("display_name") or item.get("author_name")
    username = item.get("username") or item.get("login") or item.get("screen_name")
    if isinstance(item.get("author"), dict):
        name = name or item["author"].get("name") or item["author"].get("display_name")
        username = username or item["author"].get("username") or item["author"].get("login")
    elif isinstance(item.get("author"), str):
        name = name or item["author"]
    if isinstance(item.get("user"), dict):
        name = name or item["user"].get("name") or item["user"].get("display_name")
        username = username or item["user"].get("username") or item["user"].get("login")
    elif isinstance(item.get("user"), str):
        username = username or item["user"]

    name_s = str(name).strip() if isinstance(name, str) and name.strip() else ""
    user_s = str(username).strip() if isinstance(username, str) and username.strip() else ""
    if name_s and user_s and name_s.lower() != user_s.lower():
        return f"{name_s} (@{user_s})"
    return name_s or (f"@{user_s}" if user_s else "")


def _extract_body(item: dict[str, Any], base_url: str) -> tuple[str, str] | None:
    for key in _HTML_BODY_KEYS:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_html_fragment(val, base_url)
    for key in _TEXT_BODY_KEYS:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            md = absolutize_links(val.strip(), base_url)
            return md, _plain_to_html(md)
    # 兼容 Reddit 等 {"data": {...}} 嵌套单条
    inner = item.get("data")
    if isinstance(inner, dict):
        return _extract_body(inner, base_url)
    return None


def _is_content_entry(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    if any(isinstance(obj.get(k), str) and obj.get(k).strip() for k in _HTML_BODY_KEYS + _TEXT_BODY_KEYS):
        return True
    inner = obj.get("data")
    if isinstance(inner, dict):
        return any(isinstance(inner.get(k), str) and inner.get(k).strip() for k in _HTML_BODY_KEYS + _TEXT_BODY_KEYS)
    return False


def _find_content_list(data: Any) -> tuple[list[dict[str, Any]], dict[str, Any] | None] | None:
    """在 JSON 顶层或 1~2 层嵌套中查找主要的内容条目数组及所在父对象。"""
    if isinstance(data, list):
        dicts = [x for x in data if _is_content_entry(x)]
        if dicts and len(dicts) >= max(1, len(data) // 2):
            return dicts, None
        return None
    if not isinstance(data, dict):
        return None

    queue: list[tuple[dict[str, Any], int]] = [(data, 0)]
    while queue:
        node, depth = queue.pop(0)
        for key in _LIST_KEYS:
            val = node.get(key)
            if isinstance(val, list) and val:
                dicts = [x for x in val if _is_content_entry(x)]
                if dicts and len(dicts) >= max(1, len(val) // 2):
                    return dicts, node
        if depth < 2:
            for val in node.values():
                if isinstance(val, dict):
                    queue.append((val, depth + 1))
    return None


def _set_page_query(base_url: str, page: int) -> str:
    parts = urlsplit(base_url)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() != "page"]
    params.append(("page", str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(params), ""))


def _current_page_num(base_url: str) -> int:
    for k, v in parse_qsl(urlsplit(base_url).query):
        if k.lower() in ("page", "p") and v.isdigit() and int(v) >= 1:
            return int(v)
    return 1


def _extract_json_pagination(
    data: Any, parent: dict[str, Any] | None, entries: list[dict[str, Any]], base_url: str
) -> tuple[str | None, list[str]]:
    """通用提取 JSON 分页线索：优先显式 next URL，其次根据总条数 / 总页数推算后续页。"""
    next_url: str | None = None
    pages: list[str] = []
    containers = [c for c in (parent, data if isinstance(data, dict) else None) if isinstance(c, dict)]

    for box in containers:
        for key in _NEXT_URL_KEYS:
            val = box.get(key)
            if isinstance(val, str) and val.strip():
                candidate = urljoin(base_url, val.strip())
                if candidate != base_url:
                    next_url = next_url or candidate
                    if candidate not in pages:
                        pages.append(candidate)
        np = box.get("next_page")
        if isinstance(np, int) and np > _current_page_num(base_url):
            candidate = _set_page_query(base_url, np)
            next_url = next_url or candidate
            if candidate not in pages:
                pages.append(candidate)

    if next_url:
        return next_url, pages

    cur_page = _current_page_num(base_url)
    total_pages: int | None = None
    total_items: int | None = None

    for box in containers:
        for key in _TOTAL_PAGE_KEYS:
            val = box.get(key)
            if isinstance(val, int) and val > cur_page:
                total_pages = max(total_pages or 0, val)
        for key in _STREAM_KEYS:
            val = box.get(key)
            if isinstance(val, list) and len(val) > len(entries):
                total_items = max(total_items or 0, len(val))
        for key in _TOTAL_COUNT_KEYS:
            val = box.get(key)
            if isinstance(val, int) and val > len(entries):
                total_items = max(total_items or 0, val)

    if total_pages is None and total_items is not None and entries:
        # 优先根据当前页最大序号判断是否已到末尾
        max_num = 0
        for e in entries:
            for k in _INDEX_KEYS:
                if isinstance(e.get(k), int):
                    max_num = max(max_num, int(e[k]))
                    break
        if max_num >= total_items:
            return None, []
        # 若单页返回条数 >= 5 直接以其作为页大小，否则按常规 20 条/页估算避免测试或小样本夸大页数
        page_size = len(entries) if len(entries) >= 5 else 20
        total_pages = math.ceil(total_items / page_size)

    if total_pages and total_pages > cur_page:
        limit = min(total_pages, cur_page + 25)
        pages = [_set_page_query(base_url, p) for p in range(cur_page + 1, limit + 1)]
        next_url = pages[0] if pages else None

    return next_url, pages


def _summarize_schema(obj: Any, depth: int = 0, max_depth: int = 3) -> Any:
    if isinstance(obj, dict):
        if depth >= max_depth:
            keys = list(obj.keys())[:12]
            suffix = f" ...(+{len(obj) - 12})" if len(obj) > 12 else ""
            return f"dict({', '.join(map(str, keys))}{suffix})"
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(obj.items()):
            if i >= 20:
                out["..."] = f"+{len(obj) - 20} keys"
                break
            out[str(k)] = _summarize_schema(v, depth + 1, max_depth)
        return out
    if isinstance(obj, list):
        if not obj:
            return "list[0]"
        sample = _summarize_schema(obj[0], depth + 1, max_depth)
        return {f"list[{len(obj)}]": sample}
    if isinstance(obj, str):
        preview = obj.replace("\n", " ")[:40]
        return f"str({len(obj)}): {preview!r}" if len(obj) > 40 else f"str: {preview!r}"
    return type(obj).__name__


def inspect_json_schema(raw_text: str, max_depth: int = 3) -> str:
    """将任意大小的 JSON 浓缩为紧凑可读的结构骨架，便于大模型编写转换脚本。"""
    raw = (raw_text or "").strip()
    if raw.startswith("<"):
        soup = BeautifulSoup(raw, "lxml")
        pre = soup.find("pre")
        raw = (pre.get_text() if pre else soup.get_text()).strip()
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return f"不是合法 JSON（{exc}）。前 500 字符：\n{raw[:500]}"
    summary = _summarize_schema(data, 0, max_depth)
    return json.dumps(summary, ensure_ascii=False, indent=2)


def extract_json_content(raw_text: str, base_url: str) -> Extracted:
    """将 JSON 文本转为格式化 Markdown、独立 HTML 快照与通用分页线索。"""
    raw = (raw_text or "").strip()
    if raw.startswith("<"):
        soup = BeautifulSoup(raw, "lxml")
        pre = soup.find("pre")
        raw = (pre.get_text() if pre else soup.get_text()).strip()

    try:
        data = json.loads(raw)
    except ValueError:
        body_html = f"<pre><code>{html.escape(raw)}</code></pre>"
        return Extracted(
            title=base_url,
            markdown=raw,
            method="json",
            snapshot_html=render_snapshot_html(base_url, base_url, body_html),
        )

    title = base_url
    if isinstance(data, dict):
        for key in _TITLE_KEYS:
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                title = val.strip()[:120]
                break

    found = _find_content_list(data)
    if found is not None:
        entries, parent = found
        md_blocks: list[str] = []
        html_blocks: list[str] = []
        for idx, raw_entry in enumerate(entries, 1):
            entry = raw_entry["data"] if isinstance(raw_entry.get("data"), dict) and not any(raw_entry.get(k) for k in _HTML_BODY_KEYS + _TEXT_BODY_KEYS) else raw_entry
            body = _extract_body(entry, base_url)
            if not body:
                continue
            body_md, body_html = body
            num = next((entry[k] for k in _INDEX_KEYS if isinstance(entry.get(k), int)), idx)
            author = _extract_author(entry)
            when = next((_format_time(entry[k]) for k in _TIME_KEYS if entry.get(k)), "")
            reply_to = entry.get("reply_to_post_number")

            head_parts = [f"#{num}"]
            if author:
                head_parts.append(author)
            if when:
                head_parts.append(when)
            if isinstance(reply_to, int) and reply_to > 0:
                head_parts.append(f"回复 #{reply_to}")
            md_blocks.append(f"## {' · '.join(head_parts)}\n\n{body_md}")

            h_parts = [f'<span class="kc-entry-num">#{num}</span>']
            if author:
                h_parts.append(f'<span class="kc-entry-author">{html.escape(author)}</span>')
            if when:
                h_parts.append(f"<span>{html.escape(when)}</span>")
            if isinstance(reply_to, int) and reply_to > 0:
                h_parts.append(f"<span>回复 #{reply_to}</span>")
            html_blocks.append(
                '<article class="kc-entry">\n'
                f'  <div class="kc-entry-head">{"".join(h_parts)}</div>\n'
                f'  <div class="kc-entry-body">{body_html}</div>\n'
                "</article>"
            )

        if md_blocks:
            markdown = "\n\n---\n\n".join(md_blocks)
            next_url, pagination = _extract_json_pagination(data, parent, entries, base_url)
            snapshot = render_snapshot_html(title, base_url, "\n".join(html_blocks))
            return Extracted(
                title=title,
                markdown=markdown,
                images=find_images(markdown),
                method="json",
                next_url=next_url,
                pagination=pagination,
                snapshot_html=snapshot,
            )

    # 单篇内容对象
    if isinstance(data, dict):
        body = _extract_body(data, base_url)
        if body:
            body_md, body_html = body
            author = _extract_author(data) or None
            when = next((_format_time(data[k]) for k in _TIME_KEYS if data.get(k)), None)
            snapshot = render_snapshot_html(
                title, base_url, f'<article class="kc-entry"><div class="kc-entry-body">{body_html}</div></article>',
            )
            return Extracted(
                title=title,
                markdown=body_md,
                author=author,
                date=when,
                images=find_images(body_md),
                method="json",
                snapshot_html=snapshot,
            )

    # 纯数据 JSON：美观缩进代码块，并给出结构诊断提示
    pretty = json.dumps(data, ensure_ascii=False, indent=2)
    md = f"```json\n{pretty}\n```"
    snapshot = render_snapshot_html(
        title, base_url, f'<article class="kc-entry"><div class="kc-entry-body"><pre><code>{html.escape(pretty)}</code></pre></div></article>',
    )
    schema_hint = inspect_json_schema(raw, max_depth=3)[:1200]
    diagnostic = (
        "未匹配到标准内容列表或正文字段，已退化为原始缩进 JSON 代码块。"
        "如果该 JSON 含有文章/评论/楼层等正文内容，请使用 run_python_transform 自行编写 Python 脚本按下方结构提取为干净的 Markdown 与 HTML 快照：\n"
        + schema_hint
    )
    return Extracted(title=title, markdown=md, method="json", snapshot_html=snapshot, diagnostic=diagnostic)
