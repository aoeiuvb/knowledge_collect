"""周期调度：APScheduler，任务定义以本项目 DB 为准，触发后只向队列投递任务。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select

from app.db.base import Database
from app.db.models import CollectTask
from app.jobs.queue import JobQueue

log = logging.getLogger(__name__)


def build_trigger(schedule: dict[str, Any] | None):
    if not schedule:
        return None
    kind = schedule.get("type")
    if kind == "interval":
        minutes = int(schedule.get("minutes") or 0)
        if minutes < 1:
            raise ValueError("间隔分钟数必须 ≥ 1")
        return IntervalTrigger(minutes=minutes)
    if kind == "cron":
        expr = str(schedule.get("expr") or "").strip()
        return CronTrigger.from_crontab(expr)
    raise ValueError(f"未知调度类型 {kind}")


def describe(schedule: dict[str, Any] | None) -> str:
    if not schedule:
        return "仅手动"
    if schedule.get("type") == "interval":
        m = int(schedule.get("minutes") or 0)
        if m % 1440 == 0:
            return f"每 {m // 1440} 天"
        if m % 60 == 0:
            return f"每 {m // 60} 小时"
        return f"每 {m} 分钟"
    return f"Cron {schedule.get('expr')}"


class Scheduler:
    def __init__(self, db: Database, queue: JobQueue) -> None:
        self.db = db
        self.queue = queue
        self.aps = AsyncIOScheduler()

    @staticmethod
    def job_id(target_type: str, target_id: int) -> str:
        return f"{target_type}:{target_id}"

    async def start(self) -> None:
        self.aps.start()
        async with self.db.session() as s:
            for task in (await s.execute(select(CollectTask))).scalars():
                self.sync("task", task.id, task.schedule, task.enabled, task.name)

    def shutdown(self) -> None:
        if self.aps.running:
            self.aps.shutdown(wait=False)

    def sync(self, target_type: str, target_id: int, schedule: dict[str, Any] | None, enabled: bool, label: str | None = None) -> None:
        jid = self.job_id(target_type, target_id)
        if self.aps.get_job(jid):
            self.aps.remove_job(jid)
        if not enabled or not schedule:
            return
        try:
            trigger = build_trigger(schedule)
        except ValueError as exc:
            log.warning("调度配置无效 %s: %s", jid, exc)
            return
        self.aps.add_job(
            self._fire,
            trigger,
            id=jid,
            args=[target_type, target_id, label],
            coalesce=True,
            misfire_grace_time=3600,
            max_instances=1,
            replace_existing=True,
        )

    def remove(self, target_type: str, target_id: int) -> None:
        jid = self.job_id(target_type, target_id)
        if self.aps.get_job(jid):
            self.aps.remove_job(jid)

    def next_run(self, target_type: str, target_id: int) -> datetime | None:
        job = self.aps.get_job(self.job_id(target_type, target_id))
        if job is None or job.next_run_time is None:
            return None
        return job.next_run_time.replace(tzinfo=None)

    def upcoming(self, limit: int = 8) -> list[dict[str, Any]]:
        jobs = [j for j in self.aps.get_jobs() if j.next_run_time]
        jobs.sort(key=lambda j: j.next_run_time)
        out = []
        for job in jobs[:limit]:
            target_type, target_id = job.id.split(":", 1)
            out.append(
                {
                    "target_type": target_type,
                    "target_id": int(target_id),
                    "label": job.args[2] if len(job.args) > 2 else None,
                    "next_run_at": job.next_run_time.replace(tzinfo=None).isoformat(),
                }
            )
        return out

    async def _fire(self, target_type: str, target_id: int, label: str | None = None) -> None:
        await self.queue.submit(target_type, target_id, trigger="schedule", label=label)
