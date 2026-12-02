"""ORM → API 字典。"""

from __future__ import annotations

from typing import Any

from app.core.timeutil import iso
from app.db.models import CollectTask, Document, Run
from app.jobs.scheduler import describe


def task_dict(task: CollectTask, next_run=None) -> dict[str, Any]:
    return {
        "id": task.id,
        "name": task.name,
        "prompt": task.prompt,
        "optimized_prompt": task.optimized_prompt,
        "use_optimized": task.use_optimized,
        "max_sources": task.max_sources,
        "max_steps": task.max_steps,
        "fetch_mode": task.fetch_mode or "auto",
        "proxy_mode": task.proxy_mode or "auto",
        "category_path": task.category_path,
        "schedule": task.schedule,
        "schedule_text": describe(task.schedule),
        "enabled": task.enabled,
        "last_status": task.last_status,
        "last_error": task.last_error,
        "last_run_at": iso(task.last_run_at),
        "next_run_at": iso(next_run),
        "document_id": task.document_id,
        "created_at": iso(task.created_at),
        "updated_at": iso(task.updated_at),
    }


def document_dict(doc: Document) -> dict[str, Any]:
    return {
        "id": doc.id,
        "kind": doc.kind,
        "title": doc.title,
        "category_path": doc.category_path,
        "dir_path": doc.dir_path,
        "source_url": doc.source_url,
        "version": doc.version,
        "tags": doc.tags or [],
        "engine": doc.engine,
        "excerpt": doc.excerpt,
        "content_hash": doc.content_hash,
        "created_at": iso(doc.created_at),
        "updated_at": iso(doc.updated_at),
    }


def run_dict(run: Run, with_events: bool = False) -> dict[str, Any]:
    out = {
        "id": run.id,
        "target_type": run.target_type,
        "target_id": run.target_id,
        "target_label": run.target_label,
        "trigger": run.trigger,
        "force": run.force,
        "status": run.status,
        "stage": run.stage,
        "progress": run.progress,
        "document_id": run.document_id,
        "tokens": run.tokens,
        "error": run.error,
        "created_at": iso(run.created_at),
        "started_at": iso(run.started_at),
        "ended_at": iso(run.ended_at),
    }
    if with_events:
        out["events"] = run.events or []
    return out
