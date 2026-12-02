"""统一采集任务管理：增删改查、多行纯链接自动拆分、执行与运行记录。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import delete, func, select

from app.core.container import Container
from app.db.models import CollectTask, Run
from app.jobs.queue import JobQueue
from app.jobs.scheduler import Scheduler, build_trigger
from app.services.serializers import run_dict, task_dict

URL_RE = re.compile(r"^(https?://)?([\w-]+\.)+[\w-]{2,}(:\d+)?(/\S*)?$", re.I)


class TargetError(ValueError):
    pass


def normalize_url(raw: str) -> str:
    url = raw.strip().strip("<>\"'")
    if not url:
        raise TargetError("链接为空")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parts = urlsplit(url)
    if not parts.hostname or "." not in parts.hostname:
        raise TargetError(f"无效链接：{raw}")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def looks_like_url(text: str) -> bool:
    text = text.strip()
    if not text or " " in text:
        return False
    if re.match(r"^https?://", text, re.I):
        return bool(urlsplit(text).hostname)
    return bool(URL_RE.match(text))


def split_url_lines(text: str) -> list[str] | None:
    """若输入全部由非空 URL 行组成，返回规范化并去重后的 URL 列表；否则返回 None。"""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines or not all(looks_like_url(line) for line in lines):
        return None
    urls: list[str] = []
    seen: set[str] = set()
    for line in lines:
        url = normalize_url(line)
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def validate_schedule(schedule: dict[str, Any] | None) -> dict[str, Any] | None:
    if not schedule:
        return None
    try:
        build_trigger(schedule)
    except Exception as exc:  # noqa: BLE001
        raise TargetError(f"调度配置无效：{exc}") from exc
    return schedule


class TargetService:
    def __init__(self, container: Container, queue: JobQueue, scheduler: Scheduler) -> None:
        self.c = container
        self.queue = queue
        self.scheduler = scheduler

    async def list_tasks(self) -> list[dict[str, Any]]:
        async with self.c.db.session() as s:
            rows = (await s.execute(select(CollectTask).order_by(CollectTask.updated_at.desc()))).scalars().all()
            return [task_dict(r, self.scheduler.next_run("task", r.id)) for r in rows]

    async def get_task(self, task_id: int) -> dict[str, Any]:
        async with self.c.db.session() as s:
            task = await s.get(CollectTask, task_id)
            if task is None:
                raise TargetError("采集任务不存在")
            return task_dict(task, self.scheduler.next_run("task", task.id))

    async def _create_or_reuse_url_task(self, url: str, data: dict[str, Any], run_now: bool) -> dict[str, Any]:
        schedule = validate_schedule(data.get("schedule"))
        agent = self.c.settings.agent
        async with self.c.db.session() as s:
            existing = (await s.execute(select(CollectTask).where(CollectTask.prompt == url))).scalars().first()
            created = existing is None
            if existing is None:
                task = CollectTask(
                    name=(data.get("name") or "").strip() or url[:60],
                    prompt=url,
                    max_sources=int(data.get("max_sources") or agent.max_sources),
                    max_steps=int(data.get("max_steps") or agent.max_steps),
                    fetch_mode=data.get("fetch_mode") or "auto",
                    proxy_mode=data.get("proxy_mode") or "auto",
                    category_path=data.get("category_path") or None,
                    schedule=schedule,
                    enabled=data.get("enabled", True),
                )
                s.add(task)
                await s.commit()
                await s.refresh(task)
            else:
                task = existing
        if created:
            self.scheduler.sync("task", task.id, task.schedule, task.enabled, task.name)
        out = task_dict(task, self.scheduler.next_run("task", task.id))
        out["created"] = created
        if run_now:
            run = await self.queue.submit("task", task.id, label=task.name)
            out["run_id"] = run.id
        return out

    async def create_task(self, data: dict[str, Any], run_now: bool = False) -> dict[str, Any]:
        prompt = (data.get("prompt") or "").strip()
        if not prompt:
            raise TargetError("采集内容不能为空")
        urls = split_url_lines(prompt)
        if urls and len(urls) == 1 and not data.get("optimized_prompt"):
            return await self._create_or_reuse_url_task(urls[0], data, run_now=run_now)

        schedule = validate_schedule(data.get("schedule"))
        agent = self.c.settings.agent
        task = CollectTask(
            name=(data.get("name") or "").strip() or re.sub(r"\s+", " ", prompt)[:40],
            prompt=prompt,
            optimized_prompt=data.get("optimized_prompt"),
            use_optimized=bool(data.get("use_optimized")),
            max_sources=int(data.get("max_sources") or agent.max_sources),
            max_steps=int(data.get("max_steps") or agent.max_steps),
            fetch_mode=data.get("fetch_mode") or "auto",
            proxy_mode=data.get("proxy_mode") or "auto",
            category_path=data.get("category_path") or None,
            schedule=schedule,
            enabled=data.get("enabled", True),
        )
        async with self.c.db.session() as s:
            s.add(task)
            await s.commit()
            await s.refresh(task)
        self.scheduler.sync("task", task.id, task.schedule, task.enabled, task.name)
        out = task_dict(task, self.scheduler.next_run("task", task.id))
        out["created"] = True
        if run_now:
            run = await self.queue.submit("task", task.id, label=task.name)
            out["run_id"] = run.id
        return out

    async def create_tasks_batch(self, raw_input: str, common: dict[str, Any] | None = None, run_now: bool = True) -> list[dict[str, Any]]:
        text = (raw_input or "").strip()
        if not text:
            raise TargetError("输入为空")
        common = dict(common or {})
        urls = split_url_lines(text)
        if urls:
            return [await self._create_or_reuse_url_task(url, common, run_now=run_now) for url in urls]
        common["prompt"] = text
        return [await self.create_task(common, run_now=run_now)]

    async def update_task(self, task_id: int, patch: dict[str, Any]) -> dict[str, Any]:
        if "schedule" in patch:
            patch["schedule"] = validate_schedule(patch["schedule"])
        async with self.c.db.session() as s:
            task = await s.get(CollectTask, task_id)
            if task is None:
                raise TargetError("采集任务不存在")
            for key in (
                "name", "prompt", "optimized_prompt", "use_optimized",
                "max_sources", "max_steps", "fetch_mode", "proxy_mode",
                "category_path", "schedule", "enabled",
            ):
                if key in patch:
                    setattr(task, key, patch[key])
            await s.commit()
            await s.refresh(task)
        self.scheduler.sync("task", task.id, task.schedule, task.enabled, task.name)
        return task_dict(task, self.scheduler.next_run("task", task.id))

    async def delete_task(self, task_id: int) -> None:
        async with self.c.db.session() as s:
            await s.execute(delete(CollectTask).where(CollectTask.id == task_id))
            await s.commit()
        self.scheduler.remove("task", task_id)

    async def run_task(self, task_id: int, force: bool = False) -> dict[str, Any]:
        async with self.c.db.session() as s:
            task = await s.get(CollectTask, task_id)
            if task is None:
                raise TargetError("采集任务不存在")
            label = task.name
        run = await self.queue.submit("task", task_id, force=force, label=label)
        return run_dict(run)

    # ---------- 快捷采集 ----------
    async def quick_collect(self, text: str) -> dict[str, Any]:
        items = await self.create_tasks_batch(text, run_now=True)
        return {"kind": "task", "items": items}

    # ---------- 运行记录 ----------
    async def list_runs(
        self, *, status: str | None = None, target_type: str | None = None,
        target_id: int | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        async with self.c.db.session() as s:
            q = select(Run)
            if status:
                q = q.where(Run.status.in_(status.split(",")))
            if target_type:
                q = q.where(Run.target_type == target_type)
            if target_id:
                q = q.where(Run.target_id == target_id)
            total = (await s.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
            rows = (await s.execute(q.order_by(Run.id.desc()).limit(limit).offset(offset))).scalars().all()
            items = []
            for r in rows:
                item = run_dict(r)
                live = self.queue.live_snapshot(r.id)
                if live is not None:
                    item["stage"] = live["stage"]
                    item["progress"] = live["progress"]
                    item["tokens"] = live["tokens"]
                items.append(item)
            return {"total": total, "items": items}

    async def get_run(self, run_id: int) -> dict[str, Any]:
        async with self.c.db.session() as s:
            run = await s.get(Run, run_id)
            if run is None:
                raise TargetError("运行记录不存在")
            out = run_dict(run, with_events=True)
        live = self.queue.live_snapshot(run_id)
        if live is not None:
            out["stage"] = live["stage"]
            out["progress"] = live["progress"]
            out["tokens"] = live["tokens"]
            out["events"] = live["events"]
        return out

    async def clear_runs(self) -> int:
        async with self.c.db.session() as s:
            result = await s.execute(delete(Run).where(Run.status.notin_(("queued", "running"))))
            await s.commit()
            return result.rowcount or 0
