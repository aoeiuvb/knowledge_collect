"""运行时设置读写与连通性/指纹自检。"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from app.core.container import Container
from app.fetcher.http_fetcher import HttpFetcher
from app.llm.client import LLMClient

MASK = "••••••"


def mask_key(key: str) -> str:
    if not key:
        return ""
    return MASK + key[-4:] if len(key) > 4 else MASK


class SettingsService:
    def __init__(self, container: Container, on_change=None) -> None:
        self.c = container
        self.on_change = on_change

    def get(self) -> dict[str, Any]:
        data = self.c.settings.model_dump()
        data["llm"]["api_key"] = mask_key(self.c.settings.llm.api_key)
        data["llm"]["has_api_key"] = bool(self.c.settings.llm.api_key)
        data["prompts"] = {"overridden": sorted(self.c.settings.prompts.templates)}
        data["paths"] = {"knowledge_root": str(self.c.config.knowledge_root), "data_dir": str(self.c.config.data_dir)}
        return data

    async def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        patch = dict(patch)
        patch.pop("paths", None)
        patch.pop("prompts", None)
        llm = patch.get("llm")
        if isinstance(llm, dict):
            llm.pop("has_api_key", None)
            key = llm.get("api_key")
            if key is None or (isinstance(key, str) and key.startswith(MASK)):
                llm.pop("api_key", None)
        await self.c.update_settings(patch)
        if self.on_change:
            await self.on_change(self.c.settings)
        return self.get()

    def prompt_templates(self) -> list[dict[str, Any]]:
        return self.c.prompts.listing()

    async def set_prompt_template(self, name: str, content: str | None) -> list[dict[str, Any]]:
        templates = dict(self.c.settings.prompts.templates)
        if content and content.strip() and content.strip() != self.c.prompts.builtin(name).strip():
            templates[name] = content
        else:
            templates.pop(name, None)
        full = self.c.settings.model_dump()
        full["prompts"]["templates"] = templates
        await self.c.replace_settings(full)
        return self.prompt_templates()

    async def test_llm(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = self.c.settings.llm.model_copy(update={k: v for k, v in (override or {}).items() if v and not str(v).startswith(MASK)})
        client = LLMClient(settings.model_copy(update={"retry_budget_seconds": 0, "timeout_seconds": 60}))
        started = time.monotonic()
        try:
            models = await client.list_models()
        except Exception as exc:  # noqa: BLE001
            models = []
            list_error = str(exc)
        else:
            list_error = None
        try:
            res = await client.chat("你是连通性测试助手。", "只回复：OK", model=self.c.settings.models.summary)
            return {"ok": True, "reply": res.content[:100], "elapsed_ms": int((time.monotonic() - started) * 1000), "models": models, "list_error": list_error}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:500], "models": models, "list_error": list_error}
        finally:
            await client.close()

    async def list_models(self) -> list[str]:
        try:
            return await self.c.llm.list_models()
        except Exception:  # noqa: BLE001
            return []

    async def test_proxy(self) -> dict[str, Any]:
        fetcher = HttpFetcher(self.c.settings.fetch.model_copy(update={"timeout_seconds": 15}), self.c.settings.proxy)
        results = []
        try:
            for name, url in (("Google", "https://www.google.com/generate_204"), ("GitHub", "https://github.com/"), ("百度", "https://www.baidu.com/")):
                started = time.monotonic()
                try:
                    res = await fetcher.fetch(url)
                    results.append({"name": name, "url": url, "ok": res.status < 400, "status": res.status, "elapsed_ms": int((time.monotonic() - started) * 1000)})
                except Exception as exc:  # noqa: BLE001
                    results.append({"name": name, "url": url, "ok": False, "error": str(exc)[:200]})
        finally:
            await fetcher.close()
        return {"ok": all(r["ok"] for r in results), "results": results}

    async def test_fingerprint(self, engine: str = "http") -> dict[str, Any]:
        url = "https://tls.peet.ws/api/all"
        try:
            if engine == "browser":
                res = await self.c.fetcher.browser.fetch(url)
            else:
                res = await self.c.fetcher.http.fetch(url)
            m = re.search(r"\{.*\}", res.text, re.S)
            data = json.loads(m.group(0)) if m else {}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "engine": engine, "error": str(exc)[:500]}
        tls = data.get("tls") or {}
        h2 = data.get("http2") or {}
        headers: list[str] = []
        for frame in h2.get("sent_frames") or []:
            if frame.get("frame_type") == "HEADERS":
                headers = frame.get("headers") or []
        return {
            "ok": True, "engine": engine, "ip": data.get("ip"), "http_version": data.get("http_version"),
            "user_agent": data.get("user_agent"), "ja3_hash": tls.get("ja3_hash"), "ja4": tls.get("ja4"),
            "akamai_fingerprint": h2.get("akamai_fingerprint"), "headers": headers,
        }
