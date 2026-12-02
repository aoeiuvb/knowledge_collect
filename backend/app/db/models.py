"""ORM 模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.timeutil import now


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class CollectTask(TimestampMixin, Base):
    """统一采集任务（底层沿用 prompt_tasks 表，平滑兼容历史数据与迁移后的旧链接订阅）。"""

    __tablename__ = "prompt_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    prompt: Mapped[str] = mapped_column(Text)
    optimized_prompt: Mapped[str | None] = mapped_column(Text)
    use_optimized: Mapped[bool] = mapped_column(Boolean, default=False)
    max_sources: Mapped[int] = mapped_column(Integer, default=20)
    max_steps: Mapped[int] = mapped_column(Integer, default=30)
    fetch_mode: Mapped[str] = mapped_column(String(16), default="auto")  # auto / http / browser
    proxy_mode: Mapped[str] = mapped_column(String(16), default="auto")  # auto / proxy / direct
    category_path: Mapped[str | None] = mapped_column(String(512))
    schedule: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))


# 兼容别名
PromptTask = CollectTask


class Document(TimestampMixin, Base):
    """知识文档（对应知识库中的一个文件夹）。"""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="task")  # task（兼容历史 link / prompt）
    title: Mapped[str] = mapped_column(String(512))
    category_path: Mapped[str] = mapped_column(String(512), index=True)
    dir_path: Mapped[str] = mapped_column(String(1024), unique=True)  # 相对知识根目录
    source_url: Mapped[str | None] = mapped_column(String(2048))
    content_hash: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer, default=1)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    engine: Mapped[str | None] = mapped_column(String(16))
    excerpt: Mapped[str | None] = mapped_column(Text)


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(80))
    snapshot_dir: Mapped[str] = mapped_column(String(1024))
    note: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Run(Base):
    """一次采集执行记录。"""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16), index=True)  # task
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    target_label: Mapped[str | None] = mapped_column(String(1024))
    trigger: Mapped[str] = mapped_column(String(16), default="manual")  # manual / schedule
    force: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    stage: Mapped[str | None] = mapped_column(String(32))
    progress: Mapped[int] = mapped_column(Integer, default=0)
    events: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    document_id: Mapped[int | None] = mapped_column(Integer)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)


class DomainProfile(Base):
    """域名抓取画像：记录引擎偏好与直连偏好。"""

    __tablename__ = "domain_profiles"

    domain: Mapped[str] = mapped_column(String(255), primary_key=True)
    preferred_engine: Mapped[str] = mapped_column(String(16), default="http")
    prefer_direct: Mapped[bool] = mapped_column(Boolean, default=False)
    success_streak: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
