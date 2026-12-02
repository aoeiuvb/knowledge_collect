"""知识文档：列表/搜索、内容视图、移动、删除、版本历史/对比/回滚、目录树。"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select, text

from app.core.container import Container
from app.db.models import CollectTask, Document, DocumentVersion
from app.services.document_writer import fts_delete, fts_upsert
from app.services.serializers import document_dict
from app.storage.bundle import RAW_HTML, RAW_MD, SOURCES_DIR, front_matter, parse_front_matter
from app.storage.category_tree import scan
from app.storage.knowledge_store import sanitize_category, sanitize_name
from app.core.timeutil import iso


class DocumentError(ValueError):
    pass


def _summary_file(files: list[str]) -> str | None:
    tops = [f for f in files if "/" not in f and f.endswith(".md") and f != RAW_MD]
    return tops[0] if tops else None


def _rewrite_title(summary_md: str, title: str, version: int | None = None) -> str:
    meta, body = parse_front_matter(summary_md)
    meta["title"] = title
    if version is not None:
        meta["version"] = version
    body = re.sub(r"^#\s+[^\n]*", f"# {title}", body, count=1)
    return front_matter(meta) + body


class DocumentService:
    def __init__(self, container: Container) -> None:
        self.c = container

    async def _get(self, s, doc_id: int) -> Document:
        doc = await s.get(Document, doc_id)
        if doc is None:
            raise DocumentError("文档不存在")
        return doc

    async def list(self, *, q: str | None = None, category: str | None = None, tag: str | None = None,
                   kind: str | None = None, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        async with self.c.db.session() as s:
            query = select(Document)
            if q and q.strip():
                term = q.strip()
                like = f"%{term}%"
                if len(term) >= 3:
                    fts = '"' + term.replace('"', '""') + '"'
                    ids = (await s.execute(text("SELECT doc_id FROM documents_fts WHERE documents_fts MATCH :q"), {"q": fts})).scalars().all()
                    query = query.where(or_(Document.id.in_(ids), Document.title.like(like)))
                else:
                    query = query.where(or_(Document.title.like(like), Document.category_path.like(like)))
            if category:
                query = query.where(or_(Document.category_path == category, Document.category_path.like(category + "/%")))
            if tag:
                query = query.where(func.json_extract(Document.tags, "$").like(f'%"{tag}"%'))
            if kind:
                query = query.where(Document.kind == kind)
            total = (await s.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
            rows = (await s.execute(query.order_by(Document.updated_at.desc()).limit(limit).offset(offset))).scalars().all()
            return {"total": total, "items": [document_dict(d) for d in rows]}

    async def detail(self, doc_id: int) -> dict[str, Any]:
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
            versions = (await s.execute(select(DocumentVersion).where(DocumentVersion.document_id == doc_id).order_by(DocumentVersion.version.desc()))).scalars().all()
            task = (await s.execute(select(CollectTask).where(CollectTask.document_id == doc_id))).scalars().first()
        files = await asyncio.to_thread(self.c.store.list_files, doc.dir_path)
        summary_name = _summary_file(files)
        summary = self.c.store.read_text(doc.dir_path, summary_name) if summary_name else ""
        _, summary_body = parse_front_matter(summary)
        summary_body = re.sub(r"^#\s+[^\n]*\n+", "", summary_body.lstrip(), count=1)
        sources = []
        for d in sorted({f.split("/")[1] for f in files if f.startswith(SOURCES_DIR + "/") and f.count("/") >= 2}):
            raw = f"{SOURCES_DIR}/{d}/{RAW_MD}"
            url = None
            if raw in files:
                head = self.c.store.read_text(doc.dir_path, raw)[:2000]
                m = re.search(r"> 来源：<([^>]+)>", head)
                url = m.group(1) if m else None
            sources.append({"dir": f"{SOURCES_DIR}/{d}", "name": d, "url": url})
        out = document_dict(doc)
        out.update({
            "summary": summary_body,
            "summary_file": summary_name,
            "has_raw": RAW_MD in files,
            "has_html": RAW_HTML in files,
            "files": files,
            "sources": sources,
            "abs_dir": str(self.c.store.resolve(doc.dir_path)),
            "versions": [{"version": v.version, "note": v.note, "content_hash": v.content_hash, "created_at": iso(v.created_at)} for v in versions],
            "task_id": task.id if task else None,
        })
        return out

    async def read_file(self, doc_id: int, rel_file: str) -> Path:
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
        path = self.c.store.resolve(f"{doc.dir_path}/{rel_file}")
        doc_root = self.c.store.resolve(doc.dir_path)
        if doc_root not in path.parents or not path.is_file():
            raise DocumentError("文件不存在")
        return path

    async def read_text(self, doc_id: int, rel_file: str) -> str:
        path = await self.read_file(doc_id, rel_file)
        return path.read_text(encoding="utf-8", errors="replace")

    async def move(self, doc_id: int, category_path: str, title: str | None = None) -> dict[str, Any]:
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
            old_rel = doc.dir_path
            new_title = sanitize_name(title, 60) if title and title.strip() else doc.title
            new_name = new_title if new_title != doc.title else None
            new_rel = await asyncio.to_thread(self.c.store.move, old_rel, sanitize_category(category_path), new_name)
            if new_title != doc.title:
                summary_name = self.c.store.summary_filename(new_rel)
                path = self.c.store.resolve(f"{new_rel}/{summary_name}")
                if path.is_file():
                    path.write_text(_rewrite_title(path.read_text(encoding="utf-8"), new_title), encoding="utf-8")
            doc.dir_path = new_rel
            doc.category_path = new_rel.rsplit("/", 1)[0]
            doc.title = new_title
            await s.commit()
            result = document_dict(doc)
        if self.c.git:
            await self.c.git.commit([old_rel, new_rel], f"知识整理: 移动 {new_title}")
        return result

    async def update_tags(self, doc_id: int, tags: list[str]) -> dict[str, Any]:
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
            doc.tags = [t.strip() for t in tags if t.strip()]
            await s.commit()
            return document_dict(doc)

    async def delete(self, doc_id: int, delete_files: bool) -> None:
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
            rel = doc.dir_path
            await fts_delete(s, doc_id)
            await s.delete(doc)
            await s.commit()
        await asyncio.to_thread(self.c.versions.delete_all, doc_id)
        if delete_files:
            await asyncio.to_thread(self.c.store.delete, rel)
            if self.c.git:
                await self.c.git.commit([rel], f"知识整理: 删除 {Path(rel).name}")

    async def diff(self, doc_id: int, a: int, b: int, file: str = "summary") -> dict[str, Any]:
        from app.storage.versioning import unified_diff

        vs = self.c.versions

        def pick(version: int) -> tuple[str, str | None]:
            files = vs.files(doc_id, version)
            name = _summary_file(files) if file == "summary" else (RAW_MD if file == "raw" else file)
            if name is None:
                return "", None
            raw = vs.read_text(doc_id, version, name)
            if raw is not None and file == "summary":
                raw = parse_front_matter(raw)[1]
            return name, raw

        a_name, a_text = await asyncio.to_thread(pick, a)
        b_name, b_text = await asyncio.to_thread(pick, b)
        if a_text is None and b_text is None:
            raise DocumentError("版本快照不存在")
        return {
            "a": a, "b": b, "file": file,
            "diff": unified_diff(a_text, b_text, f"v{a}/{a_name}", f"v{b}/{b_name}"),
            "a_text": a_text or "", "b_text": b_text or "",
        }

    async def version_text(self, doc_id: int, version: int, file: str = "summary") -> str:
        files = self.c.versions.files(doc_id, version)
        name = _summary_file(files) if file == "summary" else RAW_MD
        content = self.c.versions.read_text(doc_id, version, name) if name else None
        if content is None:
            raise DocumentError("版本快照不存在")
        return parse_front_matter(content)[1] if file == "summary" else content

    async def rollback(self, doc_id: int, version: int) -> dict[str, Any]:
        vs = self.c.versions
        files = vs.files(doc_id, version)
        if not files:
            raise DocumentError("版本快照不存在")
        async with self.c.db.session() as s:
            doc = await self._get(s, doc_id)
            new_version = doc.version + 1
            current_summary = self.c.store.summary_filename(doc.dir_path)
            old_summary = _summary_file(files)
            src_dir = vs.path(doc_id, version)
            payload: dict[str, bytes | str] = {}
            content_hash = doc.content_hash
            for f in files:
                data = (src_dir / f).read_bytes()
                if f == old_summary:
                    text_ = data.decode("utf-8")
                    meta, _ = parse_front_matter(text_)
                    content_hash = str(meta.get("content_hash") or content_hash)
                    payload[current_summary] = _rewrite_title(text_, doc.title, new_version)
                else:
                    payload[f] = data
            abs_dir = await asyncio.to_thread(self.c.store.write_bundle, doc.dir_path, payload)
            snap = await asyncio.to_thread(vs.snapshot, doc_id, new_version, abs_dir)
            doc.version = new_version
            doc.content_hash = content_hash
            s.add(DocumentVersion(document_id=doc_id, version=new_version, content_hash=content_hash, snapshot_dir=snap, note=f"回滚自 v{version}"))
            summary_text = payload[current_summary]
            await fts_upsert(s, doc_id, doc.title, summary_text if isinstance(summary_text, str) else "", doc.tags or [])
            await s.commit()
            rel, title = doc.dir_path, doc.title
        if self.c.git:
            await self.c.git.commit([rel], f"知识整理: {title} 回滚至 v{version}")
        return await self.detail(doc_id)

    async def category_tree(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(scan, self.c.store.root)

    async def tags(self) -> list[dict[str, Any]]:
        async with self.c.db.session() as s:
            rows = (await s.execute(select(Document.tags))).scalars().all()
        counts: dict[str, int] = {}
        for tags in rows:
            for t in tags or []:
                counts[t] = counts.get(t, 0) + 1
        return [{"tag": k, "count": v} for k, v in sorted(counts.items(), key=lambda x: -x[1])]
