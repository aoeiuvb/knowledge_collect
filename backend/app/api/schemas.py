"""请求体模型。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ScheduleIn(BaseModel):
    type: Literal["interval", "cron"]
    minutes: int | None = None
    expr: str | None = None


class TaskCreate(BaseModel):
    name: str | None = None
    prompt: str
    optimized_prompt: str | None = None
    use_optimized: bool = False
    max_sources: int | None = Field(default=None, ge=1, le=500)
    max_steps: int | None = Field(default=None, ge=3, le=500)
    fetch_mode: Literal["auto", "http", "browser"] = "auto"
    proxy_mode: Literal["auto", "proxy", "direct"] = "auto"
    category_path: str | None = None
    schedule: ScheduleIn | None = None
    enabled: bool = True
    run_now: bool = False


class TaskBatchCreate(BaseModel):
    input: str
    max_sources: int | None = Field(default=None, ge=1, le=500)
    max_steps: int | None = Field(default=None, ge=3, le=500)
    fetch_mode: Literal["auto", "http", "browser"] = "auto"
    proxy_mode: Literal["auto", "proxy", "direct"] = "auto"
    category_path: str | None = None
    schedule: ScheduleIn | None = None
    enabled: bool = True
    run_now: bool = True


class TaskUpdate(BaseModel):
    name: str | None = None
    prompt: str | None = None
    optimized_prompt: str | None = None
    use_optimized: bool | None = None
    max_sources: int | None = Field(default=None, ge=1, le=500)
    max_steps: int | None = Field(default=None, ge=3, le=500)
    fetch_mode: Literal["auto", "http", "browser"] | None = None
    proxy_mode: Literal["auto", "proxy", "direct"] | None = None
    category_path: str | None = None
    schedule: ScheduleIn | None = None
    enabled: bool | None = None


class OptimizeIn(BaseModel):
    prompt: str


class QuickCollectIn(BaseModel):
    input: str


class MoveIn(BaseModel):
    category_path: str
    title: str | None = None


class TagsIn(BaseModel):
    tags: list[str]


class TemplateIn(BaseModel):
    content: str | None = None


def patch_dict(model: BaseModel) -> dict[str, Any]:
    """只取客户端显式传入的字段（允许显式传 null 清空 schedule/category 等）。"""
    return model.model_dump(exclude_unset=True)
