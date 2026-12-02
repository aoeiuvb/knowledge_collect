"""文档写入：规划目录 → 原子写入 → 版本快照 → DB/全文索引 → git 提交。"""

from __future__ import annotations

import asyncio
import re
from typing import Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.container import Container
from app.db.models import Document, DocumentVersion
from app.storage.bundle import parse_front_matter

FileBuilder = Callable[[str, int], dict[str, bytes | str]]  # (summary_filename, version) → files


def make_excerpt(summary_md: str, limit: int = 220) -> str:
    _, body = parse_front_matter(summary_md)
    m = re.search(r"##\s*TL;DR\s*\n+(.+?)(?:\n##|\Z)", body, re.S)
    text_ = m.group(1) if m else body
    text_ = re.sub(r"[#>*`\[\]]|\(http[^)]*\)", "", text_)
    text_ = re.sub(r"\s+", " ", text_).strip()
    return text_[:limit]


async def fts_upsert(session: AsyncSession, doc_id: int, title: str, content: str, tags: list[str]) -> None:
    await session.execute(text("DELETE FROM documents_fts WHERE doc_id = :id"), {"id": doc_id})
    await session.execute(
        text("INSERT INTO documents_fts(title, content, tags, doc_id) VALUES (:t, :c, :g, :id)"),
        {"t": title, "c": content[:300_000], "g": " ".join(tags), "id": doc_id},
    )


async def fts_delete(session: AsyncSession, doc_id: int) -> None:
    await session.execute(text("DELETE FROM documents_fts WHERE doc_id = :id"), {"id": doc_id})


class DocumentWriter:
    def __init__(self, container: Container) -> None:
        self.c = container

    async def save(
        self,
        session: AsyncSession,
        *,
        doc: Document | None,
        kind: str,
        category: str,
        title: str,
        source_url: str | None,
        content_hash: str,
        tags: list[str],
        engine: str | None,
        build_files: FileBuilder,
        index_text: str,
        note: str,
    ) -> tuple[Document, str | None]:
        """返回 (文档, git 提交说明)。session 由调用方提交。"""
        store = self.c.store
        if doc is None:
            rel = store.plan_dir(category, title)
            version = 1
        else:
            rel = doc.dir_path
            version = doc.version + 1
        summary_filename = store.summary_filename(rel)
        files = build_files(summary_filename, version)
        abs_dir = await asyncio.to_thread(store.write_bundle, rel, files)

        summary_md = files[summary_filename]
        summary_text = summary_md if isinstance(summary_md, str) else summary_md.decode("utf-8")
        excerpt = make_excerpt(summary_text)
        if doc is None:
            doc = Document(
                kind=kind, title=title, category_path=rel.rsplit("/", 1)[0], dir_path=rel, source_url=source_url,
                content_hash=content_hash, version=version, tags=tags, engine=engine, excerpt=excerpt,
            )
            session.add(doc)
            await session.flush()
        else:
            doc.version = version
            doc.content_hash = content_hash
            doc.engine = engine
            doc.excerpt = excerpt
            doc.source_url = source_url or doc.source_url
            if tags and not doc.tags:
                doc.tags = tags

        snapshot = await asyncio.to_thread(self.c.versions.snapshot, doc.id, version, abs_dir)
        session.add(DocumentVersion(document_id=doc.id, version=version, content_hash=content_hash, snapshot_dir=snapshot, note=note))
        await fts_upsert(session, doc.id, doc.title, summary_text + "\n" + index_text, doc.tags or [])
        git_msg = await self.c.git.commit([rel], f"知识采集: {doc.title} v{version}") if self.c.git else None
        return doc, git_msg
