"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import library, targets
from app.api.deps import Services
from app.core.config import AppConfig, load_config
from app.core.container import Container
from app.core.events import EventBus
from app.db.base import Database
from app.jobs.queue import JobQueue
from app.jobs.scheduler import Scheduler
from app.services.agent_collect_service import AgentCollectService
from app.services.dashboard_service import DashboardService
from app.services.document_service import DocumentError, DocumentService
from app.services.llm_tasks import LLMTasks
from app.services.settings_service import SettingsService
from app.services.target_service import TargetError, TargetService
from app.storage.knowledge_store import StorageError

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def build_services(config: AppConfig, *, task_handler=None) -> Services:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    config.knowledge_root.mkdir(parents=True, exist_ok=True)
    db = Database(config.data_dir / "knowledge_collect.db")
    await db.init()
    bus = EventBus()
    container = Container(config, db, bus)
    await container.load()
    queue = JobQueue(db, bus, container.settings.fetch.concurrency)
    handler = task_handler or AgentCollectService(container).run
    queue.register("task", handler)
    queue.register("prompt", handler)
    scheduler = Scheduler(db, queue)

    async def on_settings_change(settings):
        await queue.set_concurrency(settings.fetch.concurrency)

    return Services(
        container=container,
        queue=queue,
        scheduler=scheduler,
        targets=TargetService(container, queue, scheduler),
        documents=DocumentService(container),
        settings=SettingsService(container, on_settings_change),
        dashboard=DashboardService(container, scheduler),
        llm_tasks=LLMTasks(container),
    )


def create_app(config: AppConfig | None = None, *, services_factory=None) -> FastAPI:
    config = config or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        services = await (services_factory(config) if services_factory else build_services(config))
        app.state.services = services
        await services.queue.start()
        await services.scheduler.start()
        try:
            yield
        finally:
            services.container.bus.close()
            services.scheduler.shutdown()
            await services.queue.stop()
            await services.container.close()
            await services.container.db.close()

    app = FastAPI(title="knowledge_collect", version=__version__, lifespan=lifespan)

    @app.exception_handler(TargetError)
    @app.exception_handler(DocumentError)
    @app.exception_handler(StorageError)
    async def _bad_request(_: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(FileNotFoundError)
    async def _not_found(_: Request, exc: Exception):
        return JSONResponse({"detail": f"文件不存在：{exc}"}, status_code=404)

    app.include_router(targets.router, prefix="/api")
    app.include_router(library.router, prefix="/api")

    if (FRONTEND_DIST / "assets").is_dir() and (FRONTEND_DIST / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="static")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            candidate = (FRONTEND_DIST / full_path).resolve()
            if full_path and candidate.is_file() and FRONTEND_DIST in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
