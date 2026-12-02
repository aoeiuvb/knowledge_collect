"""在 Camoufox 原生鼠标拟真之上补充点击、拖动、长按和输入节奏。"""

from __future__ import annotations

import asyncio
import math
import random
from typing import Any


class BrowserInput:
    def __init__(self, page: Any) -> None:
        self.page = page

    @staticmethod
    async def pause() -> None:
        await asyncio.sleep(random.uniform(0.12, 0.32))

    async def click(self, x: float, y: float) -> None:
        await self.pause()
        await self.page.mouse.move(x, y)
        await self.page.mouse.click(x, y, delay=random.randint(65, 150))

    async def click_element(self, element: Any) -> None:
        await self.pause()
        await element.hover(timeout=3000)
        await element.click(timeout=3000, delay=random.randint(65, 150))

    async def drag(self, points: list[tuple[float, float]], duration_ms: int) -> None:
        await self.pause()
        await self.page.mouse.move(*points[0])
        lengths = [math.dist(start, end) for start, end in zip(points, points[1:])]
        total_length = sum(lengths) or 1
        try:
            await self.page.mouse.down()
            await asyncio.sleep(random.uniform(0.06, 0.13))
            for start, end, length in zip(points, points[1:], lengths):
                # Camoufox 会在相邻目标点之间补齐原生轨迹，避免重复插值拖慢手势。
                steps = max(2, min(8, math.ceil(length / 60)))
                duration = duration_ms / 1000 * length / total_length
                for step in range(1, steps + 1):
                    fraction = step / steps
                    progress = fraction * fraction * (3 - 2 * fraction)
                    await self.page.mouse.move(
                        start[0] + (end[0] - start[0]) * progress,
                        start[1] + (end[1] - start[1]) * progress,
                    )
                    await asyncio.sleep(duration / steps * random.uniform(0.85, 1.15))
            await asyncio.sleep(random.uniform(0.06, 0.16))
        finally:
            await self.page.mouse.up()

    async def hold(self, x: float, y: float, duration_ms: int) -> None:
        await self.pause()
        await self.page.mouse.move(x, y)
        try:
            await self.page.mouse.down()
            await asyncio.sleep(duration_ms / 1000)
        finally:
            await self.page.mouse.up()

    async def type_text(self, element: Any, text: str) -> None:
        await self.click_element(element)
        await element.press("ControlOrMeta+A", timeout=3000)
        await element.press("Backspace", timeout=3000)
        for character in text:
            await element.type(character, delay=random.randint(55, 160), timeout=3000)

    async def press(self, element: Any, key: str) -> None:
        await self.pause()
        await element.press(key, delay=random.randint(65, 150), timeout=3000)

    async def scroll(self, delta_y: int) -> None:
        await self.pause()
        remaining = delta_y
        while remaining:
            amount = min(abs(remaining), random.randint(70, 160))
            step = amount if remaining > 0 else -amount
            await self.page.mouse.wheel(0, step)
            remaining -= step
            await asyncio.sleep(random.uniform(0.05, 0.12))
