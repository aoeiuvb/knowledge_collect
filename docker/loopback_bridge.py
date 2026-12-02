#!/usr/bin/env python3
"""容器内 loopback TCP 透明转发器。

用于 rootless Docker (--disable-host-loopback) 场景下，将容器内 127.0.0.1:<port>
透明桥接到外部容器或宿主机局域网代理，保证宿主机 config.yaml / SQLite 中的
localhost 配置在容器内与宿主机开发模式下双向无缝兼容。

环境变量：
  KC_PORT_FORWARDS="7863=llm-gateway:7863,10808=192.0.2.10:10818"
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

log = logging.getLogger("loopback_bridge")
_CHUNK_SIZE = 65536
_CONNECT_TIMEOUT = 10.0


def _validate_port(raw: str, *, allow_zero: bool = False) -> int:
    try:
        port = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"非法端口：{raw!r}") from exc
    low = 0 if allow_zero else 1
    if not (low <= port <= 65535):
        raise ValueError(f"端口超出范围：{port}")
    return port


def parse_forwards(spec: str) -> list[tuple[int, str, int]]:
    """解析逗号分隔的转发规则：<local_port>=<target_host>:<target_port>。"""
    rules: list[tuple[int, str, int]] = []
    for raw_item in (spec or "").split(","):
        item = raw_item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"转发规则缺少 '='：{item!r}")
        local_part, target_part = item.split("=", 1)
        local_port = _validate_port(local_part)
        if ":" not in target_part:
            raise ValueError(f"目标地址缺少端口：{target_part!r}")
        target_host, target_port_str = target_part.rsplit(":", 1)
        target_host = target_host.strip().strip("[]")
        if not target_host:
            raise ValueError(f"目标主机为空：{item!r}")
        target_port = _validate_port(target_port_str)
        rules.append((local_port, target_host, target_port))
    return rules


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(_CHUNK_SIZE):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass


class LoopbackBridge:
    def __init__(self, rules: list[tuple[int, str, int]], bind_host: str = "127.0.0.1") -> None:
        self.rules = rules
        self.bind_host = bind_host
        self._servers: list[asyncio.AbstractServer] = []
        self._tasks: set[asyncio.Task[None]] = set()
        self.bound_ports: dict[int, int] = {}

    async def start(self) -> None:
        for local_port, target_host, target_port in self.rules:
            server = await asyncio.start_server(
                self._make_handler(target_host, target_port),
                host=self.bind_host,
                port=local_port,
            )
            actual_port = server.sockets[0].getsockname()[1]
            self._servers.append(server)
            self.bound_ports[local_port] = actual_port
            log.info("loopback 转发已启动：%s:%d -> %s:%d", self.bind_host, actual_port, target_host, target_port)

    def _make_handler(self, target_host: str, target_port: int):
        async def handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
            task = asyncio.current_task()
            if task is not None:
                self._tasks.add(task)
            upstream_writer: asyncio.StreamWriter | None = None
            try:
                upstream_reader, upstream_writer = await asyncio.wait_for(
                    asyncio.open_connection(target_host, target_port),
                    timeout=_CONNECT_TIMEOUT,
                )
                await asyncio.gather(
                    _pipe(client_reader, upstream_writer),
                    _pipe(upstream_reader, client_writer),
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("转发连接失败 (%s:%d): %s", target_host, target_port, exc)
            finally:
                for writer in (upstream_writer, client_writer):
                    if writer is not None:
                        try:
                            writer.close()
                            await writer.wait_closed()
                        except Exception:  # noqa: BLE001
                            pass
                if task is not None:
                    self._tasks.discard(task)

        return handle

    async def close(self) -> None:
        for server in self._servers:
            server.close()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        for server in self._servers:
            await server.wait_closed()
        self._servers.clear()
        self.bound_ports.clear()


async def _run_cli() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    spec = os.environ.get("KC_PORT_FORWARDS", "")
    rules = parse_forwards(spec)
    if not rules:
        log.info("未配置 KC_PORT_FORWARDS，退出转发器。")
        return 0

    bridge = LoopbackBridge(rules)
    await bridge.start()

    ready_file = os.environ.get("KC_BRIDGE_READY_FILE", "").strip()
    if ready_file:
        Path(ready_file).write_text("ready\n", encoding="utf-8")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    try:
        await stop.wait()
    finally:
        await bridge.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run_cli()))
