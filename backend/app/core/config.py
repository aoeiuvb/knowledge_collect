"""启动级静态配置（config.yaml）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parents[2]


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8600


class StorageConfig(BaseModel):
    knowledge_root: str = "~/docs/知识"
    data_dir: str = "./data"


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    defaults: dict[str, Any] = Field(default_factory=dict)
    config_path: str | None = None

    @property
    def knowledge_root(self) -> Path:
        return Path(self.storage.knowledge_root).expanduser().resolve()

    @property
    def data_dir(self) -> Path:
        path = Path(self.storage.data_dir).expanduser()
        if not path.is_absolute():
            base = Path(self.config_path).parent if self.config_path else BACKEND_DIR
            path = base / path
        return path.resolve()


def _apply_env_overrides(cfg: AppConfig) -> AppConfig:
    if knowledge_root := os.environ.get("KC_KNOWLEDGE_ROOT", "").strip():
        cfg.storage.knowledge_root = knowledge_root
    if data_dir := os.environ.get("KC_DATA_DIR", "").strip():
        cfg.storage.data_dir = data_dir
    return cfg


def load_config(path: str | os.PathLike | None = None) -> AppConfig:
    """按优先级加载：显式参数 > KC_CONFIG 环境变量 > backend/config.yaml > config.example.yaml。

    环境变量 KC_KNOWLEDGE_ROOT / KC_DATA_DIR 始终优先覆盖 storage 路径，便于容器挂载解耦。
    """
    candidates = []
    if path:
        candidates.append(Path(path))
    if os.environ.get("KC_CONFIG"):
        candidates.append(Path(os.environ["KC_CONFIG"]))
    candidates += [BACKEND_DIR / "config.yaml", BACKEND_DIR / "config.example.yaml"]
    for candidate in candidates:
        if candidate.is_file():
            data = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
            cfg = AppConfig.model_validate(data)
            cfg.config_path = str(candidate.resolve())
            return _apply_env_overrides(cfg)
    return _apply_env_overrides(AppConfig())
