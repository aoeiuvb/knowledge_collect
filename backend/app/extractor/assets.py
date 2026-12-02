"""图片本地化：下载 Markdown 中的远程图片到 assets/ 并改写链接。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

_EXT_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
    "image/bmp": ".bmp",
    "image/x-icon": ".ico",
}

AssetDownloader = Callable[..., Awaitable[Any]]


@dataclass
class LocalizedAssets:
    markdown: str
    files: dict[str, bytes] = field(default_factory=dict)  # 相对路径 → 内容
    failed: list[str] = field(default_factory=list)
    url_map: dict[str, str] = field(default_factory=dict)  # 原始远程 URL → 本地相对路径


def _guess_ext(url: str, content_type: str, content: bytes) -> str:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in _EXT_BY_MIME:
        return _EXT_BY_MIME[mime]
    if content[:8].startswith(b"\x89PNG"):
        return ".png"
    if content[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if content[:4] == b"GIF8":
        return ".gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    if b"<svg" in content[:500]:
        return ".svg"
    ext = mimetypes.guess_extension(mime) if mime else None
    if ext:
        return ext
    path_ext = re.search(r"\.(png|jpe?g|gif|webp|svg|avif|bmp)$", urlsplit(url).path, re.I)
    return "." + path_ext.group(1).lower() if path_ext else ".img"


async def localize_images(
    markdown: str,
    images: list[str],
    download: AssetDownloader,
    *,
    referer: str,
    prefix: str = "assets",
    max_images: int = 80,
    concurrency: int = 4,
) -> LocalizedAssets:
    result = LocalizedAssets(markdown=markdown)
    sem = asyncio.Semaphore(concurrency)
    mapping: dict[str, str] = {}

    async def one(url: str) -> None:
        async with sem:
            try:
                asset = await download(url, referer=referer)
                content = asset.content
                if not content:
                    raise ValueError("空内容")
                ctype = (asset.content_type or "").lower()
                if ctype and not ctype.startswith("image/") and "octet-stream" not in ctype:
                    raise ValueError(f"非图片类型 {ctype}")
                name = hashlib.sha1(content).hexdigest()[:12] + _guess_ext(url, ctype, content)
                rel = f"{prefix}/{name}"
                result.files[rel] = content
                mapping[url] = rel
            except Exception as exc:  # noqa: BLE001
                log.info("图片下载失败 %s: %s", url, exc)
                result.failed.append(url)

    await asyncio.gather(*(one(u) for u in images[:max_images]))
    md = markdown
    for url, rel in mapping.items():
        md = md.replace(f"]({url}", f"]({rel}").replace(f"](<{url}>", f"](<{rel}>")
    result.markdown = md
    result.url_map = mapping
    return result
