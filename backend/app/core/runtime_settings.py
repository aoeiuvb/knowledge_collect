"""运行时设置模型：持久化在 settings 表，前端可修改并热生效。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_MODEL = "gpt-4o-mini"


class LLMSettings(BaseModel):
    base_url: str = "http://localhost:7863/v1"
    api_key: str = ""
    timeout_seconds: int = 300
    retry_budget_seconds: int = 900
    reasoning_effort: str | None = "medium"
    temperature: float | None = None
    max_tokens: int | None = 32768
    # 单次请求允许送入的正文字符上限，超过则分段总结
    chunk_chars: int = 60000


class ModelRoles(BaseModel):
    summary: str = DEFAULT_MODEL
    classify: str = DEFAULT_MODEL
    agent: str = DEFAULT_MODEL
    optimize: str = "gpt-4o"


class ProxySettings(BaseModel):
    mode: Literal["none", "system", "custom"] = "custom"
    url: str = "http://127.0.0.1:10808"
    bypass: list[str] = Field(
        default_factory=lambda: [
            "localhost", "127.0.0.1", "::1", "*.local",
            "*.cn", "*.zhihu.com", "*.baidu.com", "*.qq.com",
            "*.csdn.net", "*.cnblogs.com", "*.bilibili.com",
            "*.jianshu.com", "*.yuque.com", "*.gitee.com", "*.oschina.net",
        ]
    )


class FetchSettings(BaseModel):
    concurrency: int = 3
    domain_interval_min: float = 2.0
    domain_interval_max: float = 5.0
    timeout_seconds: int = 30
    browser_headless: bool = True
    browser_idle_seconds: int = 600
    manual_verify_enabled: bool = False
    manual_verify_timeout_seconds: int = 300
    max_images: int = 80
    accept_language: str = "zh-CN,zh;q=0.9,en;q=0.8"
    allow_private_hosts: bool = False


class StorageSettings(BaseModel):
    git_auto_commit: bool = False


class AgentSettings(BaseModel):
    max_steps: int = 30
    max_sources: int = 20


class PromptOverrides(BaseModel):
    """提示词模板覆盖：key 为模板名（summarize/classify/...），value 为内容。"""

    templates: dict[str, str] = Field(default_factory=dict)


class RuntimeSettings(BaseModel):
    llm: LLMSettings = Field(default_factory=LLMSettings)
    models: ModelRoles = Field(default_factory=ModelRoles)
    proxy: ProxySettings = Field(default_factory=ProxySettings)
    fetch: FetchSettings = Field(default_factory=FetchSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    prompts: PromptOverrides = Field(default_factory=PromptOverrides)

    @classmethod
    def from_defaults(cls, defaults: dict[str, Any] | None) -> "RuntimeSettings":
        return cls.model_validate(defaults or {})


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out
