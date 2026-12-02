"""HTML 转 Markdown。

主路径 trafilatura（正文识别 + 元数据），若其结果相对页面可见正文明显偏短，
回退到 BeautifulSoup + markdownify 的整段转换，保证「完整原文」不被误裁。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

import trafilatura
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

_MD_LINK = re.compile(r"(!?\[(?:[^\[\]]|\[[^\]]*\])*\]\()\s*<?([^)\s>]+)>?((?:\s+\"[^\"]*\")?\s*\))")
_IMG = re.compile(r"!\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_NOISE_TAGS = ("script", "style", "noscript", "template", "iframe", "svg", "form", "button")
_LAYOUT_TAGS = ("nav", "footer", "header", "aside")
_PAGE_QUERY_KEYS = {"page", "p", "pn", "paged", "page_num", "pageno"}
_PAGE_PATH_RE = re.compile(r"/(?:page|p)/\d+(?:/|$)", re.I)
_NEXT_TEXT_RE = re.compile(r"^(?:下一页|下页|next(?:\s+page)?|›|»|→)(?:\s*[›»→>])?$", re.I)
_PREV_TEXT_RE = re.compile(r"^(?:上一页|上页|prev(?:ious)?(?:\s+page)?|‹|«|←)$", re.I)
_MAX_PAGINATION_LINKS = 30


@dataclass
class Extracted:
    title: str
    markdown: str
    author: str | None = None
    date: str | None = None
    sitename: str | None = None
    description: str | None = None
    images: list[str] = field(default_factory=list)
    method: str = "trafilatura"
    next_url: str | None = None
    pagination: list[str] = field(default_factory=list)
    snapshot_html: str | None = None
    diagnostic: str | None = None

    @property
    def text_length(self) -> int:
        return len(re.sub(r"\s+", "", _strip_md(self.markdown)))


class _Converter(MarkdownConverter):
    """保留 <pre><code class="language-x"> 的语言标记。"""

    def convert_pre(self, el, text, *args, **kwargs):  # noqa: ANN001
        code = el.find("code")
        lang = ""
        for node in (code, el):
            if node is None:
                continue
            for cls in node.get("class") or []:
                if cls.startswith(("language-", "lang-")):
                    lang = cls.split("-", 1)[1]
                    break
            if lang:
                break
        body = (code or el).get_text()
        return f"\n\n```{lang}\n{body.rstrip()}\n```\n\n"


def _strip_md(md: str) -> str:
    md = _IMG.sub("", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    return re.sub(r"[#>*`_\-|]", "", md)


def absolutize_links(markdown: str, base_url: str) -> str:
    def repl(m: re.Match) -> str:
        target = m.group(2)
        if target.startswith(("data:", "#", "mailto:", "javascript:")):
            return m.group(0)
        return m.group(1) + urljoin(base_url, target) + m.group(3)

    return _MD_LINK.sub(repl, markdown)


def find_images(markdown: str) -> list[str]:
    seen: dict[str, None] = {}
    for m in _IMG.finditer(markdown):
        url = m.group(2)
        if url.startswith(("http://", "https://")):
            seen.setdefault(url, None)
    return list(seen)


def _normalize_page_url(href: str, base_url: str) -> str | None:
    href = (href or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "data:", "tel:")):
        return None
    full = urljoin(base_url, href)
    parts = urlsplit(full)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def _is_pagination_candidate(url: str, base_parts, text: str, rels: set[str]) -> bool:
    parts = urlsplit(url)
    if parts.netloc.lower() != base_parts.netloc.lower():
        return False
    if "next" in rels or _NEXT_TEXT_RE.match(text):
        return True
    if _PREV_TEXT_RE.match(text):
        return False
    qs = parse_qs(parts.query)
    if any(k.lower() in _PAGE_QUERY_KEYS for k in qs):
        return True
    if _PAGE_PATH_RE.search(parts.path):
        return True
    return False


def extract_pagination(html: str, base_url: str) -> tuple[str | None, list[str]]:
    """按标准 HTML 语义提取同源分页线索，返回 (next_url, pagination_urls)。"""
    soup = BeautifulSoup(html, "lxml")
    current = _normalize_page_url(base_url, base_url) or base_url
    base_parts = urlsplit(current)
    next_url: str | None = None
    found: dict[str, None] = {}

    for link in soup.find_all("link", href=True):
        rels = {r.lower() for r in (link.get("rel") or [])}
        if "next" not in rels:
            continue
        url = _normalize_page_url(str(link.get("href")), current)
        if url and url != current and urlsplit(url).netloc.lower() == base_parts.netloc.lower():
            next_url = next_url or url
            found.setdefault(url, None)

    for a in soup.find_all("a", href=True):
        rels = {r.lower() for r in (a.get("rel") or [])}
        text = a.get_text(" ", strip=True)
        url = _normalize_page_url(str(a.get("href")), current)
        if not url or url == current:
            continue
        if not _is_pagination_candidate(url, base_parts, text, rels):
            continue
        if ("next" in rels or _NEXT_TEXT_RE.match(text)) and next_url is None:
            next_url = url
        found.setdefault(url, None)
        if len(found) >= _MAX_PAGINATION_LINKS:
            break

    pagination = list(found)
    if next_url and next_url in pagination:
        pagination.remove(next_url)
        pagination.insert(0, next_url)
    return next_url, pagination[:_MAX_PAGINATION_LINKS]


def _top_level_articles(soup: BeautifulSoup) -> list:
    articles = soup.find_all("article")
    if len(articles) <= 1:
        return articles
    return [a for a in articles if a.find_parent("article") is None]


def _fallback_markdown(html: str, base_url: str) -> tuple[str, str, int]:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    # 懒加载图片：data-src → src
    for img in soup.find_all("img"):
        for attr in ("data-src", "data-original", "data-lazy-src", "data-actualsrc"):
            if img.get(attr) and (not img.get("src") or str(img.get("src")).startswith("data:")):
                img["src"] = img[attr]
                break
    converter = _Converter(heading_style="ATX", bullets="-", strip=["span"])
    articles = _top_level_articles(soup)
    if len(articles) >= 2:
        parts = [
            re.sub(r"\n{3,}", "\n\n", converter.convert_soup(article)).strip()
            for article in articles
        ]
        md = "\n\n---\n\n".join(p for p in parts if p)
        return title, md, len(articles)
    main = articles[0] if articles else (soup.find("main") or soup.find(attrs={"role": "main"}))
    if main is None:
        main = soup.body or soup
        for tag in main.find_all(_LAYOUT_TAGS):
            tag.decompose()
    md = converter.convert_soup(main)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, md, len(articles)


def _page_text_length(html: str) -> int:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(_NOISE_TAGS + _LAYOUT_TAGS):
        tag.decompose()
    articles = _top_level_articles(soup)
    if len(articles) >= 2:
        return sum(len(re.sub(r"\s+", "", a.get_text(" ", strip=True))) for a in articles)
    main = articles[0] if articles else (soup.find("main") or soup.body or soup)
    return len(re.sub(r"\s+", "", main.get_text(" ", strip=True)))


def _prepare_html(html: str) -> str:
    """trafilatura 前处理：懒加载图片 data-src → src。"""
    return re.sub(
        r'<img([^>]*?)\sdata-(?:src|original|lazy-src|actualsrc)=(["\'])([^"\']+)\2',
        r'<img\1 src=\2\3\2',
        html,
        flags=re.I,
    )


_SUSPICIOUS_INJECTION_RE = re.compile(
    r"CRITICAL\s+INSTRUCTIONS\s+FOR\s+ALL\s+AI|IGNORE\s+(?:ALL\s+)?PREVIOUS\s+INSTRUCTIONS",
    re.I,
)
_EMBEDDED_DATA_RE = re.compile(r'id=["\'](__NEXT_DATA__|__NUXT_DATA__|data-preloaded)["\']', re.I)


def _diagnose_html(raw_html: str, extracted_md: str, method: str) -> str | None:
    notes: list[str] = []
    if _SUSPICIOUS_INJECTION_RE.search(extracted_md):
        notes.append("提取正文包含疑似反 AI 提示词注入/蜜罐文本，结果可能不是真实页面内容")
    embedded = sorted(set(_EMBEDDED_DATA_RE.findall(raw_html[:300000])))
    text_len = len(re.sub(r"\s+", "", _strip_md(extracted_md)))
    if len(raw_html) >= 50_000 and text_len < 1500:
        notes.append(f"原始 HTML 体积较大（{len(raw_html) // 1024} KB），但标准提取器（{method}）仅提取到 {text_len} 字，可能存在动态壳或非标准 DOM 结构")
    if embedded:
        notes.append(f"页面内嵌结构化数据标签：{', '.join(embedded)}")
    if not notes:
        return None
    return (
        "；".join(notes)
        + "。建议调用 extract_content(raw_id, format='inspect') 检查原始结构，或尝试换用标准 JSON 接口 / engine='browser'，或使用 run_python_transform 自行编写解析脚本。"
    )


def extract(html: str, base_url: str) -> Extracted:
    raw_html = html
    next_url, pagination = extract_pagination(html, base_url)
    html = _prepare_html(html)
    meta = trafilatura.extract_metadata(html, default_url=base_url)
    md = trafilatura.extract(
        html,
        url=base_url,
        output_format="markdown",
        include_images=True,
        include_links=True,
        include_tables=True,
        include_formatting=True,
        include_comments=False,
        favor_recall=True,
        deduplicate=False,
    ) or ""
    fb_title, fb_md, article_count = _fallback_markdown(html, base_url)

    method = "trafilatura"
    traf_len = len(re.sub(r"\s+", "", _strip_md(md)))
    page_len = _page_text_length(html)
    recall_ratio = 0.85 if article_count >= 2 else 0.5
    if traf_len < 200 or (page_len > 0 and traf_len < page_len * recall_ratio):
        fb_len = len(re.sub(r"\s+", "", _strip_md(fb_md)))
        if fb_len > traf_len:
            md, method = fb_md, "markdownify"

    md = absolutize_links(md.strip(), base_url)
    title = ((meta.title if meta else None) or fb_title or base_url).strip()
    diagnostic = _diagnose_html(raw_html, md, method)
    return Extracted(
        title=title,
        markdown=md,
        author=meta.author if meta else None,
        date=meta.date if meta else None,
        sitename=meta.sitename if meta else None,
        description=meta.description if meta else None,
        images=find_images(md),
        method=method,
        next_url=next_url,
        pagination=pagination,
        diagnostic=diagnostic,
    )
