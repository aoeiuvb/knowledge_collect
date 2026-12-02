"""人工验证协调器：在抓取任务与前端交互之间同步人机验证等待状态。"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from app.core.events import EventBus
from app.core.timeutil import now
from app.fetcher.base import domain_of

VerifyDecision = Literal["continue", "cancel"]
WaitOutcome = Literal["continue", "cancel", "timeout", "window_closed"]


@dataclass
class PendingVerification:
    id: str
    run_id: int | None
    url: str
    domain: str
    created_at: str
    timeout_seconds: int
    expires_at: str
    hint: str | None = None
    decision: VerifyDecision | None = None
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "url": self.url,
            "domain": self.domain,
            "created_at": self.created_at,
            "timeout_seconds": self.timeout_seconds,
            "expires_at": self.expires_at,
            "hint": self.hint,
        }


class ManualVerifyBroker:
    """管理当前等待人工处理的验证请求，并通过 EventBus 推送状态变化。"""

    def __init__(self, bus: EventBus | None = None) -> None:
        self._bus = bus
        self._pending: dict[str, PendingVerification] = {}

    def list_pending(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self._pending.values()]

    def create(
        self,
        url: str,
        *,
        run_id: int | None = None,
        timeout_seconds: int = 300,
        hint: str | None = None,
    ) -> PendingVerification:
        created = now()
        expires = created + timedelta(seconds=max(1, timeout_seconds))
        item = PendingVerification(
            id=uuid.uuid4().hex[:12],
            run_id=run_id,
            url=url,
            domain=domain_of(url),
            created_at=created.isoformat(),
            timeout_seconds=max(1, timeout_seconds),
            expires_at=expires.isoformat(),
            hint=hint,
        )
        self._pending[item.id] = item
        if self._bus is not None:
            self._bus.publish({"type": "verify_required", **item.to_dict()})
        return item

    def resolve(self, verify_id: str, decision: VerifyDecision) -> bool:
        item = self._pending.pop(verify_id, None)
        if item is None:
            return False
        item.decision = decision
        item._event.set()
        if self._bus is not None:
            self._bus.publish(
                {
                    "type": "verify_resolved",
                    "id": item.id,
                    "run_id": item.run_id,
                    "decision": decision,
                }
            )
        return True

    def cleanup(self, verify_id: str, reason: str = "closed") -> None:
        item = self._pending.pop(verify_id, None)
        if item is None:
            return
        if not item._event.is_set():
            item.decision = "cancel"
            item._event.set()
        if self._bus is not None:
            self._bus.publish(
                {
                    "type": "verify_resolved",
                    "id": item.id,
                    "run_id": item.run_id,
                    "decision": reason,
                }
            )

    def cancel_by_run(self, run_id: int) -> None:
        ids = [vid for vid, item in self._pending.items() if item.run_id == run_id]
        for vid in ids:
            self.resolve(vid, "cancel")

    def cancel_all(self) -> None:
        for vid in list(self._pending):
            self.cleanup(vid, reason="shutdown")

    async def wait(
        self,
        pending: PendingVerification,
        *,
        on_window_closed: asyncio.Event | None = None,
    ) -> WaitOutcome:
        decision_task = asyncio.create_task(pending._event.wait())
        tasks: list[asyncio.Task[bool]] = [decision_task]
        if on_window_closed is not None:
            tasks.append(asyncio.create_task(on_window_closed.wait()))
        try:
            done, rest = await asyncio.wait(
                tasks,
                timeout=pending.timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in rest:
                t.cancel()
            if rest:
                await asyncio.gather(*rest, return_exceptions=True)
            if not done:
                return "timeout"
            if decision_task in done:
                return pending.decision or "cancel"
            return "window_closed"
        except BaseException:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
