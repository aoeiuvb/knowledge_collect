"""数据库引擎、会话、初始化与历史数据平滑迁移。"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base

_FTS_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5("
    "title, content, tags, doc_id UNINDEXED, tokenize='trigram')"
)


_MIGRATIONS = (
    ("domain_profiles", "prefer_direct", "BOOLEAN NOT NULL DEFAULT 0"),
    ("prompt_tasks", "fetch_mode", "VARCHAR(16) NOT NULL DEFAULT 'auto'"),
    ("prompt_tasks", "proxy_mode", "VARCHAR(16) NOT NULL DEFAULT 'auto'"),
)


async def _migrate_legacy_sources(conn) -> None:
    """将旧版 sources 表中的链接订阅幂等迁入统一的 prompt_tasks 表，并修正历史 runs 引用。"""
    exists = (
        await conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table' AND name='sources'")
    ).fetchone()
    if exists:
        cols = {r[1] for r in (await conn.exec_driver_sql("PRAGMA table_info(sources)")).fetchall()}
        proxy_expr = "COALESCE(proxy_mode, 'auto')" if "proxy_mode" in cols else "'auto'"
        fetch_expr = "COALESCE(fetch_mode, 'auto')" if "fetch_mode" in cols else "'auto'"
        rows = (
            await conn.exec_driver_sql(
                f"SELECT id, url, title, category_path, {fetch_expr}, {proxy_expr}, summary_hint, "
                "schedule, enabled, last_status, last_error, last_run_at, document_id, created_at, updated_at "
                "FROM sources ORDER BY id"
            )
        ).fetchall()
        for row in rows:
            (
                old_id, url, title, category_path, fetch_mode, proxy_mode, summary_hint,
                schedule, enabled, last_status, last_error, last_run_at, document_id, created_at, updated_at,
            ) = row
            prompt = f"{url}\n\n补充要求：{summary_hint.strip()}" if summary_hint and str(summary_hint).strip() else url
            name = (title or url or "采集任务")[:250]

            existing_id = None
            if document_id is not None:
                found = (
                    await conn.execute(
                        text("SELECT id FROM prompt_tasks WHERE document_id = :doc_id LIMIT 1"),
                        {"doc_id": document_id},
                    )
                ).fetchone()
                if found:
                    existing_id = found[0]
            if existing_id is None:
                found = (
                    await conn.execute(
                        text("SELECT id FROM prompt_tasks WHERE prompt = :prompt LIMIT 1"),
                        {"prompt": prompt},
                    )
                ).fetchone()
                if found:
                    existing_id = found[0]

            if existing_id is None:
                res = await conn.execute(
                    text(
                        "INSERT INTO prompt_tasks ("
                        "name, prompt, optimized_prompt, use_optimized, max_sources, max_steps, "
                        "fetch_mode, proxy_mode, category_path, schedule, enabled, "
                        "last_status, last_error, last_run_at, document_id, created_at, updated_at"
                        ") VALUES ("
                        ":name, :prompt, NULL, 0, 20, 30, "
                        ":fetch_mode, :proxy_mode, :category_path, :schedule, :enabled, "
                        ":last_status, :last_error, :last_run_at, :document_id, :created_at, :updated_at"
                        ")"
                    ),
                    {
                        "name": name,
                        "prompt": prompt,
                        "fetch_mode": fetch_mode or "auto",
                        "proxy_mode": proxy_mode or "auto",
                        "category_path": category_path,
                        "schedule": schedule,
                        "enabled": 1 if enabled is None else enabled,
                        "last_status": last_status,
                        "last_error": last_error,
                        "last_run_at": last_run_at,
                        "document_id": document_id,
                        "created_at": created_at,
                        "updated_at": updated_at,
                    },
                )
                new_task_id = res.lastrowid
            else:
                new_task_id = existing_id

            await conn.execute(
                text(
                    "UPDATE runs SET target_type = 'task', target_id = :new_id "
                    "WHERE target_type = 'source' AND target_id = :old_id"
                ),
                {"new_id": new_task_id, "old_id": old_id},
            )
        if rows:
            await conn.exec_driver_sql("DELETE FROM sources")

    await conn.exec_driver_sql("UPDATE runs SET target_type = 'task' WHERE target_type = 'prompt'")


class Database:
    def __init__(self, path: Path | str) -> None:
        url = "sqlite+aiosqlite:///" + (str(path) if str(path) != ":memory:" else ":memory:")
        self.engine = create_async_engine(url, future=True)
        self.session = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

        @event.listens_for(self.engine.sync_engine, "connect")
        def _pragma(dbapi_conn, _record):  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    async def init(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.exec_driver_sql(_FTS_DDL)
            for table, column, ddl in _MIGRATIONS:
                rows = (await conn.exec_driver_sql(f"PRAGMA table_info({table})")).fetchall()
                if rows and column not in {r[1] for r in rows}:
                    await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            await _migrate_legacy_sources(conn)

    async def close(self) -> None:
        await self.engine.dispose()
