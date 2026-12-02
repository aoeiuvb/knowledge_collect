"""单次执行上下文：阶段/进度/日志事件，推送到事件总线并持久化到 runs 表。"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from app.core.events import EventBus
from app.core.timeutil import now
from app.db.base import Database
from app.db.models import Run

log = logging.getLogger(__name__)

MAX_PERSISTED_EVENTS = 2000
PERSIST_THROTTLE_SECONDS = 2.5

STAGE_LABELS = {
    "queued": "排队中",
    "fetch": "抓取页面",
    "extract": "提取正文",
    "assets": "下载图片",
    "classify": "智能归类",
    "summarize": "生成总结",
    "research": "联网研究",
    "synthesize": "综合总结",
    "save": "写入知识库",
    "done": "完成",
}


class CollectError(Exception):
    """可预期的采集失败（信息直接展示给用户）。"""


@dataclass
class RunOutcome:
    status: str  # success / unchanged
    document_id: int | None = None
    message: str | None = None
    label: str | None = None  # 完成后更新运行记录的显示名（如文档标题）


class RunContext:
    def __init__(
        self,
        db: Database,
        bus: EventBus,
        run_id: int,
        target_type: str,
        target_id: int,
        *,
        trigger: str = "manual",
    ) -> None:
        self.db = db
        self.bus = bus
        self.run_id = run_id
        self.target_type = target_type
        self.target_id = target_id
        self.trigger = trigger
        self.stage = "queued"
        self.progress = 0
        self.tokens = 0
        self.events: list[dict[str, Any]] = []
        self._seq = 0
        self._dirty = False
        self._last_persist = 0.0
        self._persist_lock = asyncio.Lock()
        self._persist_task: asyncio.Task[None] | None = None

    @property
    def allow_manual_verify(self) -> bool:
        return self.trigger != "schedule"

    def snapshot(self) -> dict[str, Any]:
        """返回运行中任务的实时状态与完整事件历史快照，供详情接口零延迟读取。"""
        return {
            "stage": self.stage,
            "progress": self.progress,
            "tokens": self.tokens,
            "events": list(self.events[-MAX_PERSISTED_EVENTS:]),
        }

    def _publish_update(self) -> None:
        self.bus.publish(
            {
                "type": "run_update",
                "run_id": self.run_id,
                "target_type": self.target_type,
                "target_id": self.target_id,
                "status": "running",
                "stage": self.stage,
                "stage_label": STAGE_LABELS.get(self.stage, self.stage),
                "progress": self.progress,
                "tokens": self.tokens,
            }
        )

    def _schedule_persist(self) -> None:
        """节流异步刷库：避免长耗时研究阶段只停留在内存，异常中断也能保留历史日志。"""
        self._dirty = True
        if self._persist_task is not None and not self._persist_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        delay = max(0.0, PERSIST_THROTTLE_SECONDS - (time.monotonic() - self._last_persist))

        async def _flush() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                if self._dirty:
                    await self.persist()
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001
                log.debug("节流持久化运行日志失败 run_id=%s：%s", self.run_id, exc)

        self._persist_task = loop.create_task(_flush())

    def cancel_pending_persist(self) -> None:
        if self._persist_task is not None and not self._persist_task.done():
            self._persist_task.cancel()
        self._persist_task = None

    async def stop_background_persist(self) -> None:
        task = self._persist_task
        self._persist_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def log(self, message: str, level: str = "info", **data: Any) -> None:
        self._seq += 1
        event: dict[str, Any] = {
            "seq": self._seq,
            "ts": now().isoformat(),
            "level": level,
            "stage": self.stage,
            "message": message,
        }
        if data:
            event["data"] = data
        self.events.append(event)
        if len(self.events) > MAX_PERSISTED_EVENTS + 200:
            del self.events[:-MAX_PERSISTED_EVENTS]
        self.bus.publish({"type": "run_log", "run_id": self.run_id, "event": event})
        self._schedule_persist()

    async def set_stage(self, stage: str, progress: int, message: str | None = None) -> None:
        self.stage = stage
        self.progress = progress
        self.log(message or STAGE_LABELS.get(stage, stage))
        self._publish_update()
        await self.persist()

    def bump_progress(self, progress: int) -> None:
        """阶段内推进进度（推送事件并随节流一起落库）。"""
        if progress > self.progress:
            self.progress = progress
            self._publish_update()
            self._schedule_persist()

    def add_tokens(self, n: int) -> None:
        self.tokens += int(n or 0)
        self._schedule_persist()

    async def persist(self) -> None:
        async with self._persist_lock:
            self._dirty = False
            self._last_persist = time.monotonic()
            async with self.db.session() as s:
                run = await s.get(Run, self.run_id)
                if run is None:
                    return
                run.stage = self.stage
                run.progress = self.progress
                run.tokens = self.tokens
                run.events = list(self.events[-MAX_PERSISTED_EVENTS:])
                await s.commit()
