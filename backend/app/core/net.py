"""网络策略：代理解析与 SSRF 防护（禁止访问本机回环、私网、云元数据与内部容器主机）。"""

from __future__ import annotations

import asyncio
import fnmatch
import ipaddress
import os
import socket
from typing import Callable, Literal
from urllib.parse import urlsplit

from app.core.runtime_settings import ProxySettings

ProxyMode = Literal["auto", "proxy", "direct"]
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "host.docker.internal",
    "gateway.docker.internal",
}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".lan", ".home.arpa")


class SSRFBlockedError(ValueError):
    """目标 URL 命中 SSRF 防护规则时抛出。"""


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        if _is_forbidden_ip(ip.ipv4_mapped):
            return True
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _is_private(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return _is_forbidden_ip(ip)


def _default_dns_resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    seen: list[str] = []
    for info in infos:
        addr = info[4][0]
        if addr and addr not in seen:
            seen.append(addr)
    return seen


def validate_public_url(
    url: str,
    *,
    allow_private: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> None:
    """校验 URL 是否允许抓取：仅放行 http(s)，默认拦截回环/私网/云元数据/容器内网及解析到私网的域名。"""
    parts = urlsplit((url or "").strip())
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"仅允许 http/https 协议，已拦截：{scheme or '空协议'}")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SSRFBlockedError("URL 缺少有效主机名")

    if allow_private:
        return

    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise SSRFBlockedError(f"禁止访问本机或内部域名：{host}")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_forbidden_ip(ip):
            raise SSRFBlockedError(f"禁止访问非公网 IP 地址：{host}")
        return

    # 没有任何点号的主机名（如 llm-gateway、transform-runner）一定是内部/容器主机名
    if "." not in host:
        raise SSRFBlockedError(f"禁止访问容器或局域网内部主机名：{host}")

    resolve_fn = resolver or _default_dns_resolve
    try:
        resolved = resolve_fn(host)
    except OSError:
        # 代理环境下本机 DNS 可能无法解析境外公网域名，留给后续代理/HTTP 层处理
        return

    for addr in resolved:
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_forbidden_ip(resolved_ip):
            raise SSRFBlockedError(f"域名 {host} 解析到受限内网地址（{addr}），已拦截")


async def async_validate_public_url(url: str, *, allow_private: bool = False) -> None:
    await asyncio.to_thread(validate_public_url, url, allow_private=allow_private)


def _system_proxy(scheme: str) -> str | None:
    for key in (f"{scheme}_proxy", f"{scheme.upper()}_PROXY", "all_proxy", "ALL_PROXY"):
        if os.environ.get(key):
            return os.environ[key]
    return None


def resolve_proxy(settings: ProxySettings, url: str, override: ProxyMode = "auto") -> str | None:
    """返回该 URL 应使用的代理地址；None 表示直连。"""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or host in _LOCAL_HOSTS or _is_private(host):
        return None
    if override == "direct":
        return None
    if override == "proxy":
        if settings.mode == "system":
            return _system_proxy(parts.scheme or "https") or settings.url or None
        return settings.url or _system_proxy(parts.scheme or "https")
    if settings.mode == "none":
        return None
    for pattern in settings.bypass:
        pattern = pattern.strip().lower()
        if pattern and (fnmatch.fnmatch(host, pattern) or host == pattern.lstrip("*.")):
            return None
    if settings.mode == "system":
        return _system_proxy(parts.scheme or "https")
    return settings.url or None
