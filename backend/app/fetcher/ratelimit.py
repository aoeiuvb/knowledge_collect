"""按域名限速：同一域名两次页面请求之间随机间隔，模拟人工浏览节奏。"""

from __future__ import annotations

import asyncio
import random
import time


class DomainRateLimiter:
    def __init__(self, min_interval: float = 2.0, max_interval: float = 5.0) -> None:
        self.min_interval = min_interval
        self.max_interval = max(max_interval, min_interval)
        self._next_allowed: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, domain: str) -> None:
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            allowed = self._next_allowed.get(domain, 0.0)
            if allowed > now:
                await asyncio.sleep(allowed - now)
            gap = random.uniform(self.min_interval, self.max_interval)
            self._next_allowed[domain] = time.monotonic() + gap
