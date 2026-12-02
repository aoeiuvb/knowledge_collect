"""DB 仓储：域名画像（实现抓取层 DomainProfileStore 协议）与设置存取。"""

from __future__ import annotations

from typing import Any

from app.db.base import Database
from app.db.models import DomainProfile, Setting
from app.fetcher.base import Engine

BROWSER_RETRY_HTTP_AFTER = 20


class DomainProfileRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def preferred_engine(self, domain: str) -> Engine:
        async with self.db.session() as s:
            row = await s.get(DomainProfile, domain)
            return row.preferred_engine if row else "http"  # type: ignore[return-value]

    async def prefer_direct(self, domain: str) -> bool:
        async with self.db.session() as s:
            row = await s.get(DomainProfile, domain)
            return bool(row.prefer_direct) if row else False

    async def mark_browser(self, domain: str, reason: str) -> None:
        async with self.db.session() as s:
            row = await s.get(DomainProfile, domain) or DomainProfile(domain=domain, fail_count=0)
            row.preferred_engine = "browser"
            row.success_streak = 0
            row.fail_count = (row.fail_count or 0) + 1
            row.reason = reason
            s.add(row)
            await s.commit()

    async def mark_direct(self, domain: str, reason: str) -> None:
        async with self.db.session() as s:
            row = await s.get(DomainProfile, domain) or DomainProfile(domain=domain, fail_count=0)
            row.prefer_direct = True
            row.reason = reason
            s.add(row)
            await s.commit()

    async def record_success(self, domain: str, engine: Engine) -> None:
        if engine == "http":
            return
        async with self.db.session() as s:
            row = await s.get(DomainProfile, domain)
            if row is None:
                return
            row.success_streak = (row.success_streak or 0) + 1
            # 浏览器连续成功若干次后，试探回 HTTP（若再次失败会重新标记）
            if row.success_streak >= BROWSER_RETRY_HTTP_AFTER:
                row.preferred_engine = "http"
                row.success_streak = 0
            await s.commit()


class SettingsRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, key: str) -> dict[str, Any] | None:
        async with self.db.session() as s:
            row = await s.get(Setting, key)
            return dict(row.value) if row else None

    async def put(self, key: str, value: dict[str, Any]) -> None:
        async with self.db.session() as s:
            row = await s.get(Setting, key)
            if row is None:
                s.add(Setting(key=key, value=value))
            else:
                row.value = value
            await s.commit()
