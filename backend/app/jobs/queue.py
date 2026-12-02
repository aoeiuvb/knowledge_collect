"""异步任务队列。

- submit：同一目标已有排队/执行中的任务时直接返回该任务（不重复执行）
- 并发上限可热调整
- cancel：排队中直接标记取消；执行中取消协程
- 启动恢复：上次未完成的 running 标记失败，queued 重新入队
"""

from __future__ import annotations

import asyncio
import logging
import traceback
from typing import Awaitable, Callable

from sqlalchemy import select

from app.core.events import EventBus
from app.core.timeutil import now
from app.db.base import Database
from app.db.models import CollectTask, Run
from app.fetcher.base import FetchError
from app.llm.client import LLMError
from app.services.run_context import MAX_PERSISTED_EVENTS, CollectError, RunContext, RunOutcome

log = logging.getLogger(__name__)

Handler = Callable[[RunContext, int, bool], Awaitable[RunOutcome]]
ACTIVE = ("queued", "running")
TARGET_MODELS = {"task": CollectTask, "prompt": CollectTask}


class JobQueue:
    def __init__(self, db: Database, bus: EventBus, concurrency: int = 3) -> None:
        self.db = db
        self.bus = bus
        self.handlers: dict[str, Handler] = {}
        self.concurrency = max(1, concurrency)
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._cond = asyncio.Condition()
        self._running = 0
        self._tasks: dict[int, asyncio.Task] = {}
        self._contexts: dict[int, RunContext] = {}
        self._dispatcher: asyncio.Task | None = None
        self._submit_lock = asyncio.Lock()

    def live_snapshot(self, run_id: int) -> dict[str, object] | None:
        ctx = self._contexts.get(run_id)
        return ctx.snapshot() if ctx is not None else None

    def register(self, target_type: str, handler: Handler) -> None:
        self.handlers[target_type] = handler

    async def set_concurrency(self, n: int) -> None:
        async with self._cond:
            self.concurrency = max(1, n)
            self._cond.notify_all()

    async def start(self) -> None:
        async with self.db.session() as s:
            rows = (await s.execute(select(Run).where(Run.status.in_(ACTIVE)).order_by(Run.id))).scalars().all()
            requeue = []
            for run in rows:
                if run.status == "running":
                    run.status, run.error, run.ended_at = "failed", "服务重启，任务中断", now()
                else:
                    requeue.append(run.id)
            await s.commit()
        for run_id in requeue:
            self._queue.put_nowait(run_id)
        self._dispatcher = asyncio.create_task(self._dispatch_loop())

    async def stop(self) -> None:
        if self._dispatcher:
            self._dispatcher.cancel()
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def submit(self, target_type: str, target_id: int, *, trigger: str = "manual", force: bool = False, label: str | None = None) -> Run:
        async with self._submit_lock:
            async with self.db.session() as s:
                existing = (
                    await s.execute(
                        select(Run).where(Run.target_type == target_type, Run.target_id == target_id, Run.status.in_(ACTIVE))
                    )
                ).scalars().first()
                if existing:
                    return existing
                run = Run(target_type=target_type, target_id=target_id, target_label=label, trigger=trigger, force=force, status="queued", stage="queued")
                s.add(run)
                await s.commit()
                await s.refresh(run)
        self._publish(run.id, target_type, target_id, "queued")
        self._queue.put_nowait(run.id)
        return run

    async def cancel(self, run_id: int) -> bool:
        task = self._tasks.get(run_id)
        if task:
            task.cancel()
            return True
        async with self.db.session() as s:
            run = await s.get(Run, run_id)
            if run and run.status == "queued":
                run.status, run.ended_at, run.error = "cancelled", now(), "已取消"
                await s.commit()
                self._publish(run_id, run.target_type, run.target_id, "cancelled")
                return True
        return False

    @property
    def running_ids(self) -> list[int]:
        return list(self._tasks)

    def _publish(self, run_id: int, target_type: str, target_id: int, status: str, **extra: object) -> None:
        self.bus.publish({"type": "run_update", "run_id": run_id, "target_type": target_type, "target_id": target_id, "status": status, **extra})

    async def _dispatch_loop(self) -> None:
        while True:
            run_id = await self._queue.get()
            async with self._cond:
                await self._cond.wait_for(lambda: self._running < self.concurrency)
                self._running += 1
            task = asyncio.create_task(self._execute(run_id))
            self._tasks[run_id] = task

    async def _execute(self, run_id: int) -> None:
        ctx: RunContext | None = None
        try:
            async with self.db.session() as s:
                run = await s.get(Run, run_id)
                if run is None or run.status != "queued":
                    return
                handler = self.handlers.get(run.target_type)
                run.status, run.started_at = "running", now()
                await s.commit()
                target_type, target_id, force, trigger = run.target_type, run.target_id, run.force, run.trigger
            ctx = RunContext(self.db, self.bus, run_id, target_type, target_id, trigger=trigger)
            self._contexts[run_id] = ctx
            self._publish(run_id, target_type, target_id, "running", stage="queued", progress=0)
            if handler is None:
                raise CollectError(f"未知任务类型 {target_type}")
            outcome = await handler(ctx, target_id, force)
            await self._finish(ctx, outcome.status, document_id=outcome.document_id, message=outcome.message, label=outcome.label)
        except asyncio.CancelledError:
            if ctx:
                await self._finish(ctx, "cancelled", error="已取消")
        except (CollectError, FetchError, LLMError) as exc:
            if ctx:
                await self._finish(ctx, "failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("任务 %s 执行异常", run_id)
            if ctx:
                ctx.log(traceback.format_exc()[-2000:], level="error")
                await self._finish(ctx, "failed", error=f"{type(exc).__name__}: {exc}")
        finally:
            if ctx:
                ctx.cancel_pending_persist()
            self._contexts.pop(run_id, None)
            self._tasks.pop(run_id, None)
            async with self._cond:
                self._running -= 1
                self._cond.notify_all()

    async def _finish(self, ctx: RunContext, status: str, *, document_id: int | None = None, message: str | None = None, error: str | None = None, label: str | None = None) -> None:
        if error:
            ctx.log(error, level="error")
        elif message:
            ctx.log(message)
        await ctx.stop_background_persist()
        ended = now()
        async with self.db.session() as s:
            run = await s.get(Run, ctx.run_id)
            if run:
                if label:
                    run.target_label = label
                run.status = status
                run.stage = "done" if status in ("success", "unchanged") else ctx.stage
                run.progress = 100 if status in ("success", "unchanged") else ctx.progress
                run.tokens = ctx.tokens
                run.events = list(ctx.events[-MAX_PERSISTED_EVENTS:])
                run.error = error
                run.document_id = document_id
                run.ended_at = ended
            model = TARGET_MODELS.get(ctx.target_type)
            target = await s.get(model, ctx.target_id) if model else None
            if target is not None:
                target.last_status = status
                target.last_error = error
                target.last_run_at = ended
            await s.commit()
        self._publish(ctx.run_id, ctx.target_type, ctx.target_id, status, document_id=document_id, error=error, progress=100 if status in ("success", "unchanged") else ctx.progress, tokens=ctx.tokens, message=message)
