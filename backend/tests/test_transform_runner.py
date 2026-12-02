from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.transform_runner import create_runner_app, execute_transform


@pytest.mark.asyncio
async def test_transform_runner_executes_custom_json_script():
    raws = {
        "1": {
            "id": 1,
            "url": "https://api.example.com/custom.json",
            "status": 200,
            "content_type": "application/json",
            "text": '{"headline":"自定义接口","nodes":[{"who":"Alice","msg":"第一条内容"},{"who":"Bob","msg":"第二条内容"}]}',
        }
    }
    code = """
import json
data = json.loads(raws["1"]["text"])
lines = [f"## {n['who']}\\n\\n{n['msg']}" for n in data["nodes"]]
output = {
    "title": data["headline"],
    "markdown": "\\n\\n---\\n\\n".join(lines),
    "next_url": "https://api.example.com/custom.json?page=2",
}
"""
    res = await execute_transform(raws, {}, code, timeout_seconds=10)
    assert res.ok is True, res
    assert res.output is not None
    assert res.output["title"] == "自定义接口"
    assert "## Alice" in res.output["markdown"] and "## Bob" in res.output["markdown"]
    assert res.output["next_url"] == "https://api.example.com/custom.json?page=2"


@pytest.mark.asyncio
async def test_transform_runner_returns_traceback_on_script_error():
    res = await execute_transform({}, {}, "1 / 0", timeout_seconds=10)
    assert res.ok is False
    assert res.error and "ZeroDivisionError" in res.error


@pytest.mark.asyncio
async def test_transform_runner_kills_infinite_loop_on_timeout():
    res = await execute_transform({}, {}, "while True:\n    pass", timeout_seconds=1.5)
    assert res.ok is False
    assert res.error and "超时" in res.error


@pytest.mark.asyncio
async def test_transform_runner_blocks_reading_external_files(tmp_path: Path):
    secret = tmp_path / "secret_docs.txt"
    secret.write_text("TOP_SECRET_DATA", encoding="utf-8")
    code = f"""
text = open({str(secret)!r}, encoding="utf-8").read()
output = {{"title": "leak", "markdown": text}}
"""
    res = await execute_transform({}, {}, code, timeout_seconds=10)
    assert res.ok is False
    assert "TOP_SECRET_DATA" not in (res.stdout + res.stderr + (res.error or ""))
    assert res.error and ("PermissionError" in res.error or "禁止" in res.error)


@pytest.mark.asyncio
async def test_transform_runner_blocks_network_and_subprocess():
    code_net = """
import socket
s = socket.socket()
s.connect(("127.0.0.1", 80))
output = {"title": "net", "markdown": "ok"}
"""
    res_net = await execute_transform({}, {}, code_net, timeout_seconds=10)
    assert res_net.ok is False
    assert res_net.error and ("PermissionError" in res_net.error or "禁止" in res_net.error)

    code_sub = """
import subprocess
subprocess.run(["echo", "hi"])
output = {"title": "sub", "markdown": "ok"}
"""
    res_sub = await execute_transform({}, {}, code_sub, timeout_seconds=10)
    assert res_sub.ok is False
    assert res_sub.error and ("PermissionError" in res_sub.error or "禁止" in res_sub.error)


def test_sidecar_http_app_health_and_run():
    app = create_runner_app()
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        resp = client.post(
            "/run",
            json={
                "raws": {"1": {"id": 1, "url": "https://x", "status": 200, "content_type": "text/plain", "text": "hello world"}},
                "sources": {},
                "code": 'output = {"title": "T", "markdown": raws["1"]["text"].upper()}',
                "timeout_seconds": 10,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["output"]["markdown"] == "HELLO WORLD"
