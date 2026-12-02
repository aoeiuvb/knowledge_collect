"""依赖容器：按运行时设置构建各基础设施组件，设置变更后热重建。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.core.config import AppConfig
from app.core.events import EventBus
from app.core.runtime_settings import RuntimeSettings, deep_merge
from app.db.base import Database
from app.db.repos import DomainProfileRepo, SettingsRepo
from app.fetcher.browser_fetcher import BrowserFetcher
from app.fetcher.http_fetcher import HttpFetcher
from app.fetcher.manual_verify import ManualVerifyBroker
from app.fetcher.ratelimit import DomainRateLimiter
from app.fetcher.strategy import FetchStrategy
from app.llm.client import LLMClient
from app.llm.prompts import PromptLibrary
from app.search.client import SearchClient
from app.storage.git_sync import GitSync
from app.storage.knowledge_store import KnowledgeStore
from app.storage.versioning import VersionStore

log = logging.getLogger(__name__)
SETTINGS_KEY = "runtime"
_OLD_COMPONENT_GRACE_SECONDS = 900


class Container:
    def __init__(self, config: AppConfig, db: Database, bus: EventBus) -> None:
        self.config = config
        self.db = db
        self.bus = bus
        self.settings_repo = SettingsRepo(db)
        self.settings = RuntimeSettings.from_defaults(config.defaults)
        self.store = KnowledgeStore(config.knowledge_root)
        self.versions = VersionStore(config.data_dir / "history")
        self.llm: Any = None
        self.search: Any = None
        self.fetcher: Any = None
        self.git: GitSync | None = None
        self.prompts = PromptLibrary()
        self.verify_broker = ManualVerifyBroker(bus)
        self._browser_cookies: dict[str, list[dict[str, Any]]] = {}
        self._background: set[asyncio.Task] = set()

    async def load(self) -> None:
        stored = await self.settings_repo.get(SETTINGS_KEY)
        base = RuntimeSettings.from_defaults(self.config.defaults).model_dump()
        self.settings = RuntimeSettings.model_validate(deep_merge(base, stored or {}))
        await self.settings_repo.put(SETTINGS_KEY, self.settings.model_dump())
        self.build()

    def build(self) -> None:
        s = self.settings
        self.llm = LLMClient(s.llm)
        self.search = SearchClient(s.proxy)
        self.fetcher = FetchStrategy(
            HttpFetcher(s.fetch, s.proxy),
            BrowserFetcher(
                s.fetch,
                s.proxy,
                verify_broker=self.verify_broker,
                cookie_jar=self._browser_cookies,
            ),
            DomainProfileRepo(self.db),
            DomainRateLimiter(s.fetch.domain_interval_min, s.fetch.domain_interval_max),
        )
        self.git = GitSync(self.config.knowledge_root, s.storage.git_auto_commit)
        self.prompts = PromptLibrary(s.prompts.templates)

    async def update_settings(self, patch: dict[str, Any]) -> RuntimeSettings:
        merged = deep_merge(self.settings.model_dump(), patch)
        return await self.replace_settings(merged)

    async def replace_settings(self, data: dict[str, Any]) -> RuntimeSettings:
        new_settings = RuntimeSettings.model_validate(data)
        await self.settings_repo.put(SETTINGS_KEY, new_settings.model_dump())
        old = (self.llm, self.search, self.fetcher)
        self.settings = new_settings
        self.build()
        # 进行中的任务可能仍持有旧组件，延迟关闭
        task = asyncio.create_task(self._close_later(old))
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return new_settings

    async def _close_later(self, components: tuple[Any, ...]) -> None:
        await asyncio.sleep(_OLD_COMPONENT_GRACE_SECONDS)
        await self._close(components)

    @staticmethod
    async def _close(components: tuple[Any, ...]) -> None:
        for comp in components:
            if comp is None:
                continue
            try:
                await comp.close()
            except Exception as exc:  # noqa: BLE001
                log.debug("关闭组件失败：%s", exc)

    async def close(self) -> None:
        self.verify_broker.cancel_all()
        for task in list(self._background):
            task.cancel()
        await self._close((self.llm, self.search, self.fetcher))
