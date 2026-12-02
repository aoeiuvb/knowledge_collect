"""采集智能体会话工作区：用轻量句柄 ID 承载原始响应、提取来源、合并文档与总结草稿。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.extractor.hashing import composite_hash, content_hash

if TYPE_CHECKING:
    from app.fetcher.browser_session import BrowserSession


@dataclass
class RawRecord:
    """fetch_url 抓取到的原始响应缓存。"""

    id: int
    url: str
    final_url: str
    status: int
    content_type: str
    text: str
    engine: str
    elapsed_ms: int = 0
    byte_size: int = 0


@dataclass
class SourceRecord:
    """extract_content 或 run_python_transform 产出的标准来源。"""

    id: int
    url: str
    title: str
    markdown: str
    hash_markdown: str  # 未本地化前的规范 Markdown，确保 check_unchanged 与 save_document 哈希一致
    raw_id: int | None = None
    raw_html_source: str | None = None
    snapshot_html: str | None = None
    author: str | None = None
    date: str | None = None
    images: list[str] = field(default_factory=list)
    method: str = "extract"
    engine: str = "http"
    next_url: str | None = None
    pagination: list[str] = field(default_factory=list)
    diagnostic: str | None = None
    localized_files: dict[str, bytes] = field(default_factory=dict)
    localized_url_map: dict[str, str] = field(default_factory=dict)
    localized: bool = False


@dataclass
class MergedRecord:
    """merge_sources 生成的合并原文与 HTML 快照。"""

    id: int
    title: str
    source_ids: list[int]
    markdown: str
    snapshot_html: str | None = None
    dirnames: dict[int, str] = field(default_factory=dict)


@dataclass
class AgentWorkspace:
    """单次采集运行的内存工作区（任务结束即释放）。"""

    task_id: int
    prompt: str
    force: bool
    max_sources: int
    existing_doc_id: int | None = None
    existing_content_hash: str | None = None
    existing_category: str | None = None
    existing_title: str | None = None
    existing_tags: list[str] = field(default_factory=list)
    preset_category: str | None = None
    default_fetch_mode: str = "auto"
    default_proxy_mode: str = "auto"

    raws: dict[int, RawRecord] = field(default_factory=dict)
    raw_by_key: dict[tuple[str, str, str], int] = field(default_factory=dict)
    verification_failures: dict[str, str] = field(default_factory=dict)
    browser_sessions: dict[int, tuple[BrowserSession, tuple[str, str, str]]] = field(default_factory=dict)
    sources: dict[int, SourceRecord] = field(default_factory=dict)
    source_by_key: dict[tuple[int, str], int] = field(default_factory=dict)
    merges: dict[int, MergedRecord] = field(default_factory=dict)
    summaries: dict[int, str] = field(default_factory=dict)

    async def close_browser_sessions(self) -> None:
        for session, _ in self.browser_sessions.values():
            await session.close()

    def next_raw_id(self) -> int:
        return len(self.raws) + 1

    def next_source_id(self) -> int:
        return len(self.sources) + 1

    def next_merge_id(self) -> int:
        return len(self.merges) + 1

    def next_summary_id(self) -> int:
        return len(self.summaries) + 1

    def resolve_source_ids(self, raw_ids: list | None) -> tuple[list[int], list[int]]:
        """解析并去重 source_ids，返回 (有效 ID 列表, 无效 ID 列表)。"""
        valid: list[int] = []
        missing: list[int] = []
        seen: set[int] = set()
        for item in raw_ids or []:
            try:
                sid = int(item)
            except (TypeError, ValueError):
                continue
            if sid in seen:
                continue
            seen.add(sid)
            if sid in self.sources:
                valid.append(sid)
            else:
                missing.append(sid)
        return valid, missing

    def compute_digest(self, source_ids: list[int]) -> str:
        chosen = [self.sources[i] for i in source_ids if i in self.sources]
        if not chosen:
            return ""
        if len(chosen) == 1:
            return content_hash(chosen[0].hash_markdown)
        return composite_hash([f"{s.url}|{content_hash(s.hash_markdown)}" for s in chosen])
