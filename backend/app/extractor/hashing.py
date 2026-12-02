"""内容哈希：规范化后计算，避免易变噪声（图片签名参数、空白差异）误判更新。"""

from __future__ import annotations

import hashlib
import re

_URL_QUERY = re.compile(r"(\]\([^)\s?]+)\?[^)\s]*")


def normalize(markdown: str) -> str:
    text = _URL_QUERY.sub(r"\1", markdown)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def content_hash(markdown: str) -> str:
    return "sha256:" + hashlib.sha256(normalize(markdown).encode("utf-8")).hexdigest()


def composite_hash(parts: list[str]) -> str:
    joined = "\n".join(sorted(parts))
    return "sha256:" + hashlib.sha256(joined.encode("utf-8")).hexdigest()
