"""LLM 业务任务：归类、单篇总结（长文分段）、多来源综合、提示词优化。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import AsyncIterator

from app.core.container import Container
from app.storage.category_tree import render_text, scan
from app.storage.knowledge_store import sanitize_category, sanitize_name

NOTES_MARKER = "<!-- 改动说明 -->"


@dataclass
class Classification:
    category_path: str
    title: str
    tags: list[str]


def strip_h1(markdown: str) -> str:
    text = markdown.strip()
    text = re.sub(r"^```(?:markdown|md)?\s*\n(.*)\n```$", r"\1", text, flags=re.S)
    return re.sub(r"^#\s+[^\n]*\n+", "", text, count=1).strip()


def split_chunks(text: str, size: int) -> list[str]:
    paragraphs = re.split(r"\n{2,}", text)
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        while len(para) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(para[:size])
            para = para[size:]
        if len(current) + len(para) + 2 > size and current:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current.strip():
        chunks.append(current)
    return chunks


class LLMTasks:
    def __init__(self, container: Container) -> None:
        self.c = container

    @property
    def models(self):
        return self.c.settings.models

    async def classify(self, title: str, url: str | None, excerpt: str) -> tuple[Classification, int]:
        tree = render_text(scan(self.c.store.root), max_depth=4)
        system = self.c.prompts.render("classify", tree=tree)
        user = f"原标题：{title}\n链接：{url or '无'}\n\n正文节选：\n{excerpt[:3000]}"
        try:
            data, tokens = await self.c.llm.complete_json(system, user, model=self.models.classify)
        except ValueError:
            return Classification("其他", sanitize_name(title, 60), []), 0
        if not isinstance(data, dict):
            data = {}
        tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()][:8]
        return (
            Classification(
                category_path=sanitize_category(str(data.get("category_path") or "其他")),
                title=sanitize_name(str(data.get("title") or title), 60),
                tags=tags,
            ),
            tokens,
        )

    async def summarize(self, title: str, url: str, markdown: str, hint: str | None = None, on_progress=None) -> tuple[str, int]:
        extra = f"## 用户补充要求\n{hint.strip()}" if hint and hint.strip() else ""
        rules = self.c.prompts.render("summarize", extra=extra)
        limit = max(4000, self.c.settings.llm.chunk_chars)
        model = self.models.summary
        if len(markdown) <= limit:
            res = await self.c.llm.chat(rules, f"标题：{title}\n来源：{url}\n\n原文：\n{markdown}", model=model)
            return strip_h1(res.content), res.total_tokens

        chunks = split_chunks(markdown, limit)
        tokens = 0
        notes: list[str] = []
        for i, chunk in enumerate(chunks, 1):
            if on_progress:
                on_progress(f"分段总结 {i}/{len(chunks)}")
            system = self.c.prompts.render("summarize_chunk", index=i, total=len(chunks))
            res = await self.c.llm.chat(system, f"标题：{title}\n\n{chunk}", model=model)
            tokens += res.total_tokens
            notes.append(f"### 第 {i} 段要点\n{res.content.strip()}")
        merge_system = self.c.prompts.render("summarize_merge", summarize_rules=rules)
        res = await self.c.llm.chat(merge_system, f"标题：{title}\n来源：{url}\n\n" + "\n\n".join(notes), model=model)
        return strip_h1(res.content), tokens + res.total_tokens

    async def synthesize(
        self,
        prompt: str,
        notes: str,
        sources: list[tuple[int, str, str, str]],
        on_progress=None,
    ) -> tuple[str, int]:
        """sources: [(编号, 标题, URL, 正文)]。总长超预算时自动分批提炼再合并，不暴力截断。"""
        chunk_limit = max(4000, self.c.settings.llm.chunk_chars)
        budget = chunk_limit * 2
        blocks = [
            f"### 来源 [{idx}] {title}\nURL: {url}\n\n{body}"
            for idx, title, url, body in sources
        ]
        joined = "\n\n---\n\n".join(blocks)
        system = self.c.prompts.render("synthesize", prompt=prompt, notes=notes or "无")

        if len(joined) <= budget:
            res = await self.c.llm.chat(system, joined, model=self.models.summary)
            return strip_h1(res.content), res.total_tokens

        # 超长多来源 / 多分页：按 chunk_limit 分批提炼要点，保留来源编号与 URL 供最终引用
        batches: list[str] = []
        current = ""
        for idx, title, url, body in sources:
            header = f"### 来源 [{idx}] {title}\nURL: {url}\n\n"
            pieces = split_chunks(body, max(2000, chunk_limit - len(header) - 200))
            for part_no, piece in enumerate(pieces, 1):
                part_hdr = header if len(pieces) == 1 else f"### 来源 [{idx}] {title}（第 {part_no}/{len(pieces)} 段）\nURL: {url}\n\n"
                segment = part_hdr + piece
                if current and len(current) + len(segment) + 7 > chunk_limit:
                    batches.append(current)
                    current = segment
                else:
                    current = f"{current}\n\n---\n\n{segment}" if current else segment
        if current:
            batches.append(current)

        tokens = 0
        digests: list[str] = []
        for i, batch in enumerate(batches, 1):
            if on_progress:
                on_progress(f"分批整理来源 {i}/{len(batches)}")
            chunk_sys = self.c.prompts.render("summarize_chunk", index=i, total=len(batches))
            res = await self.c.llm.chat(
                chunk_sys,
                f"用户需求：{prompt}\n请保留每个关键信息对应的来源编号 [n] 与原始链接。\n\n{batch}",
                model=self.models.summary,
            )
            tokens += res.total_tokens
            digests.append(f"### 第 {i} 批来源要点\n{res.content.strip()}")

        catalog = "\n".join(f"[{idx}] {title} — {url}" for idx, title, url, _ in sources)
        merge_user = f"## 全部来源清单\n{catalog}\n\n" + "\n\n---\n\n".join(digests)
        res = await self.c.llm.chat(system, merge_user, model=self.models.summary)
        return strip_h1(res.content), tokens + res.total_tokens

    async def optimize_stream(self, prompt: str) -> AsyncIterator[str]:
        messages = [
            {"role": "system", "content": self.c.prompts.render("optimize_prompt")},
            {"role": "user", "content": prompt},
        ]
        async for delta in self.c.llm.stream(messages, model=self.models.optimize):
            yield delta

    @staticmethod
    def split_optimized(text: str) -> tuple[str, str]:
        if NOTES_MARKER in text:
            body, notes = text.split(NOTES_MARKER, 1)
            return body.strip(), notes.strip()
        return text.strip(), ""
