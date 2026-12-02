"""知识文档、目录树、设置、总览、事件流路由。"""

from __future__ import annotations

import asyncio
import json
import mimetypes

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from sse_starlette.sse import EventSourceResponse

from app import __version__
from app.api.deps import Services, get_services
from app.api.schemas import MoveIn, TagsIn, TemplateIn

router = APIRouter()


# ---------- 知识文档 ----------
@router.get("/documents")
async def list_documents(
    q: str | None = None, category: str | None = None, tag: str | None = None, kind: str | None = None,
    limit: int = Query(200, le=1000), offset: int = 0, svc: Services = Depends(get_services),
):
    return await svc.documents.list(q=q, category=category, tag=tag, kind=kind, limit=limit, offset=offset)


@router.get("/documents/{doc_id}")
async def get_document(doc_id: int, svc: Services = Depends(get_services)):
    return await svc.documents.detail(doc_id)


@router.get("/documents/{doc_id}/text", response_class=PlainTextResponse)
async def get_document_text(doc_id: int, path: str, svc: Services = Depends(get_services)):
    return await svc.documents.read_text(doc_id, path)


@router.get("/documents/{doc_id}/file")
async def get_document_file(doc_id: int, path: str, svc: Services = Depends(get_services)):
    file = await svc.documents.read_file(doc_id, path)
    media = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    headers = {"Cache-Control": "private, max-age=300"}
    if file.suffix.lower() in (".html", ".htm"):
        # HTML 快照：禁止脚本执行
        headers["Content-Security-Policy"] = "script-src 'none'; object-src 'none'"
        media = "text/html; charset=utf-8"
    return FileResponse(file, media_type=media, headers=headers)


@router.post("/documents/{doc_id}/move")
async def move_document(doc_id: int, body: MoveIn, svc: Services = Depends(get_services)):
    return await svc.documents.move(doc_id, body.category_path, body.title)


@router.put("/documents/{doc_id}/tags")
async def update_tags(doc_id: int, body: TagsIn, svc: Services = Depends(get_services)):
    return await svc.documents.update_tags(doc_id, body.tags)


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: int, delete_files: bool = False, svc: Services = Depends(get_services)):
    await svc.documents.delete(doc_id, delete_files)
    return {"ok": True}


@router.get("/documents/{doc_id}/diff")
async def diff_document(doc_id: int, a: int, b: int, file: str = "summary", svc: Services = Depends(get_services)):
    return await svc.documents.diff(doc_id, a, b, file)


@router.get("/documents/{doc_id}/versions/{version}", response_class=PlainTextResponse)
async def version_text(doc_id: int, version: int, file: str = "summary", svc: Services = Depends(get_services)):
    return await svc.documents.version_text(doc_id, version, file)


@router.post("/documents/{doc_id}/rollback")
async def rollback_document(doc_id: int, version: int, svc: Services = Depends(get_services)):
    return await svc.documents.rollback(doc_id, version)


@router.get("/categories/tree")
async def category_tree(svc: Services = Depends(get_services)):
    return await svc.documents.category_tree()


@router.get("/tags")
async def tags(svc: Services = Depends(get_services)):
    return await svc.documents.tags()


# ---------- 设置 ----------
@router.get("/settings")
async def get_settings(svc: Services = Depends(get_services)):
    return svc.settings.get()


@router.put("/settings")
async def put_settings(body: dict, svc: Services = Depends(get_services)):
    return await svc.settings.update(body)


@router.get("/settings/models")
async def list_models(svc: Services = Depends(get_services)):
    return await svc.settings.list_models()


@router.get("/settings/prompts")
async def prompt_templates(svc: Services = Depends(get_services)):
    return svc.settings.prompt_templates()


@router.put("/settings/prompts/{name}")
async def put_prompt_template(name: str, body: TemplateIn, svc: Services = Depends(get_services)):
    return await svc.settings.set_prompt_template(name, body.content)


@router.post("/settings/test/llm")
async def test_llm(body: dict | None = None, svc: Services = Depends(get_services)):
    return await svc.settings.test_llm(body)


@router.post("/settings/test/proxy")
async def test_proxy(svc: Services = Depends(get_services)):
    return await svc.settings.test_proxy()


@router.post("/settings/test/fingerprint")
async def test_fingerprint(engine: str = "http", svc: Services = Depends(get_services)):
    return await svc.settings.test_fingerprint(engine)


# ---------- 总览 / 健康 / 事件 ----------
@router.get("/dashboard")
async def dashboard(svc: Services = Depends(get_services)):
    return await svc.dashboard.overview()


@router.get("/health")
async def health(svc: Services = Depends(get_services)):
    return {"status": "ok", "version": __version__, "knowledge_root": str(svc.container.config.knowledge_root)}


@router.get("/events")
async def events(request: Request, svc: Services = Depends(get_services)):
    bus = svc.container.bus

    async def gen():
        async with bus.subscribe() as queue:
            yield {"event": "hello", "data": json.dumps({"ok": True})}
            while not bus.closed:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    continue
                if event is None:
                    break
                yield {"event": event.get("type", "message"), "data": json.dumps(event, ensure_ascii=False, default=str)}

    return EventSourceResponse(gen(), ping=15)
