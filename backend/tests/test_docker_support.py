from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.core.config import AppConfig, load_config
from app.main import build_services, create_app


def _load_bridge_module():
    bridge_path = Path(__file__).resolve().parents[2] / "docker" / "loopback_bridge.py"
    assert bridge_path.is_file(), f"缺少文件：{bridge_path}"
    spec = importlib.util.spec_from_file_location("loopback_bridge", bridge_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_load_config_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "server:\n  host: 127.0.0.1\n  port: 8600\n"
        "storage:\n  knowledge_root: /orig/knowledge\n  data_dir: ./orig_data\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("KC_KNOWLEDGE_ROOT", raising=False)
    monkeypatch.delenv("KC_DATA_DIR", raising=False)

    base_cfg = load_config(cfg_file)
    assert base_cfg.knowledge_root == Path("/orig/knowledge").resolve()
    assert base_cfg.data_dir == (tmp_path / "orig_data").resolve()

    override_knowledge = tmp_path / "mounted_docs" / "知识"
    override_data = tmp_path / "mounted_data"
    monkeypatch.setenv("KC_KNOWLEDGE_ROOT", str(override_knowledge))
    monkeypatch.setenv("KC_DATA_DIR", str(override_data))

    env_cfg = load_config(cfg_file)
    assert env_cfg.knowledge_root == override_knowledge.resolve()
    assert env_cfg.data_dir == override_data.resolve()


def test_health_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("storage:\n  knowledge_root: /unused\n  data_dir: ./unused\n", encoding="utf-8")
    mounted_knowledge = tmp_path / "mounted" / "知识"
    mounted_data = tmp_path / "mounted_data"
    monkeypatch.setenv("KC_KNOWLEDGE_ROOT", str(mounted_knowledge))
    monkeypatch.setenv("KC_DATA_DIR", str(mounted_data))

    app = create_app(load_config(cfg_file), services_factory=build_services)
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "ok",
            "version": __version__,
            "knowledge_root": str(mounted_knowledge.resolve()),
        }


def test_parse_forwards_valid_and_invalid():
    mod = _load_bridge_module()
    assert mod.parse_forwards("") == []
    assert mod.parse_forwards("  , ") == []
    assert mod.parse_forwards("7863=llm-gateway:7863, 10808=192.0.2.10:10818") == [
        (7863, "llm-gateway", 7863),
        (10808, "192.0.2.10", 10818),
    ]
    for bad in ("7863", "abc=llm-gateway:7863", "7863=llm-gateway", "7863=:7863", "99999=a:1"):
        with pytest.raises(ValueError):
            mod.parse_forwards(bad)


@pytest.mark.asyncio
async def test_loopback_bridge_tcp_forwarding():
    mod = _load_bridge_module()

    async def echo_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while data := await reader.read(4096):
                writer.write(b"echo:" + data)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    echo_server = await asyncio.start_server(echo_handler, "127.0.0.1", 0)
    echo_port = echo_server.sockets[0].getsockname()[1]

    bridge = mod.LoopbackBridge([(0, "127.0.0.1", echo_port)])
    try:
        await bridge.start()
        listen_port = bridge.bound_ports[0]
        reader, writer = await asyncio.open_connection("127.0.0.1", listen_port)
        writer.write(b"hello-docker")
        await writer.drain()
        writer.write_eof()
        reply = await reader.read()
        assert reply == b"echo:hello-docker"
        writer.close()
        await writer.wait_closed()
    finally:
        await bridge.close()
        echo_server.close()
        await echo_server.wait_closed()
