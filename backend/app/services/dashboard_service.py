"""总览统计。"""

from __future__ import annotations

from datetime import datetime, time as dtime
from typing import Any

from sqlalchemy import func, select

from app.core.container import Container
from app.db.models import CollectTask, Document, Run
from app.jobs.scheduler import Scheduler
from app.services.serializers import document_dict, run_dict


class DashboardService:
    def __init__(self, container: Container, scheduler: Scheduler) -> None:
        self.c = container
        self.scheduler = scheduler

    async def overview(self) -> dict[str, Any]:
        today = datetime.combine(datetime.now().date(), dtime.min)
        async with self.c.db.session() as s:
            count = lambda q: s.execute(select(func.count()).select_from(q.subquery()))  # noqa: E731
            docs = (await count(select(Document))).scalar_one()
            tasks = (await count(select(CollectTask))).scalar_one()
            today_success = (await count(select(Run).where(Run.created_at >= today, Run.status == "success"))).scalar_one()
            today_failed = (await count(select(Run).where(Run.created_at >= today, Run.status == "failed"))).scalar_one()
            today_unchanged = (await count(select(Run).where(Run.created_at >= today, Run.status == "unchanged"))).scalar_one()
            tokens = (await s.execute(select(func.coalesce(func.sum(Run.tokens), 0)).where(Run.created_at >= today))).scalar_one()
            active = (await s.execute(select(Run).where(Run.status.in_(("queued", "running"))).order_by(Run.id))).scalars().all()
            recent_runs = (await s.execute(select(Run).where(Run.status.notin_(("queued", "running"))).order_by(Run.id.desc()).limit(8))).scalars().all()
            recent_docs = (await s.execute(select(Document).order_by(Document.updated_at.desc()).limit(6))).scalars().all()
        return {
            "stats": {
                "documents": docs,
                "tasks": tasks,
                "today_success": today_success,
                "today_failed": today_failed,
                "today_unchanged": today_unchanged,
                "today_tokens": int(tokens or 0),
            },
            "active_runs": [run_dict(r) for r in active],
            "recent_runs": [run_dict(r) for r in recent_runs],
            "recent_documents": [document_dict(d) for d in recent_docs],
            "upcoming": self.scheduler.upcoming(6),
        }
