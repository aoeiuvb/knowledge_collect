from __future__ import annotations

from datetime import datetime


def now() -> datetime:
    """本地时间（无时区），单用户本机部署场景下统一使用本地时间存储与展示。"""
    return datetime.now().replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None
