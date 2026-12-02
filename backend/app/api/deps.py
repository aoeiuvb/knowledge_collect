"""API 路由依赖：从 app.state 取服务实例。"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from app.core.container import Container
from app.jobs.queue import JobQueue
from app.jobs.scheduler import Scheduler
from app.services.dashboard_service import DashboardService
from app.services.document_service import DocumentService
from app.services.llm_tasks import LLMTasks
from app.services.settings_service import SettingsService
from app.services.target_service import TargetService


@dataclass
class Services:
    container: Container
    queue: JobQueue
    scheduler: Scheduler
    targets: TargetService
    documents: DocumentService
    settings: SettingsService
    dashboard: DashboardService
    llm_tasks: LLMTasks


def get_services(request: Request) -> Services:
    return request.app.state.services
