"""文档打包：把总结、原文、HTML 快照、图片与多来源组织为文件映射。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

RAW_MD = "原文.md"
RAW_HTML = "原文.html"
SOURCES_DIR = "sources"


def front_matter(meta: dict[str, Any]) -> str:
    clean = {k: v for k, v in meta.items() if v not in (None, "", [])}
    return "---\n" + yaml.safe_dump(clean, allow_unicode=True, sort_keys=False).strip() + "\n---\n\n"


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            try:
                meta = yaml.safe_load(text[4:end]) or {}
            except yaml.YAMLError:
                meta = {}
            body = text[end + 4 :].lstrip("\n")
            return (meta if isinstance(meta, dict) else {}), body
    return {}, text


@dataclass
class RawPage:
    """单个来源页面的原文。"""

    raw_markdown: str
    raw_html: str | None = None
    assets: dict[str, bytes] = field(default_factory=dict)  # 相对路径（assets/x.png）→ 内容

    def files(self, prefix: str = "") -> dict[str, bytes | str]:
        p = f"{prefix}/" if prefix else ""
        out: dict[str, bytes | str] = {f"{p}{RAW_MD}": self.raw_markdown}
        if self.raw_html is not None:
            out[f"{p}{RAW_HTML}"] = self.raw_html
        for rel, content in self.assets.items():
            out[f"{p}{rel}"] = content
        return out


@dataclass
class DocumentBundle:
    summary_markdown: str
    page: RawPage | None = None  # 链接采集：单页原文
    sources: list[tuple[str, RawPage]] = field(default_factory=list)  # 提示词采集：(子目录名, 原文)

    def files(self, summary_filename: str) -> dict[str, bytes | str]:
        out: dict[str, bytes | str] = {summary_filename: self.summary_markdown}
        if self.page is not None:
            out.update(self.page.files())
        for dirname, page in self.sources:
            out.update(page.files(f"{SOURCES_DIR}/{dirname}"))
        return out


def render_raw_markdown(title: str, url: str, markdown: str, *, author: str | None, date: str | None, fetched_at: str) -> str:
    lines = [f"> 来源：<{url}>"]
    if author:
        lines.append(f"> 作者：{author}")
    if date:
        lines.append(f"> 发布：{date}")
    lines.append(f"> 抓取：{fetched_at}")
    return f"# {title}\n\n" + "\n>\n".join(lines) + "\n\n" + markdown.strip() + "\n"
