from __future__ import annotations

import json
from typing import Any

from app.llm.agent import Agent, Tool, ToolOutput, ToolRegistry, compact_old_tool_outputs
from app.llm.client import ChatResult, extract_json
from app.llm.prompts import PromptLibrary


class ScriptedLLM:
    """按脚本返回响应的 Fake LLM。"""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = list(script)
        self.calls: list[list[dict[str, Any]]] = []

    async def complete(self, messages, *, model, tools=None):
        self.calls.append([dict(m) for m in messages])
        msg = self.script.pop(0)
        return ChatResult(message=msg, finish_reason="tool_calls" if msg.get("tool_calls") else "stop", usage={"total_tokens": 10})


def _call(name: str, args: dict[str, Any], cid: str = "c1") -> dict[str, Any]:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


async def test_agent_tool_loop_terminal():
    seen: list[str] = []

    async def search(args):
        seen.append(args["q"])
        return ToolOutput(f"结果:{args['q']}")

    async def finish(args):
        return ToolOutput("ok", data=args, terminal=True)

    tools = ToolRegistry([
        Tool("search", "搜索", {"type": "object", "properties": {"q": {"type": "string"}}}, search),
        Tool("finish", "结束", {"type": "object", "properties": {}}, finish),
    ])
    llm = ScriptedLLM([
        {"content": "先搜索", "tool_calls": [_call("search", {"q": "flink"})]},
        {"content": None, "tool_calls": [_call("bad_tool", {}, "c2"), _call("finish", {"source_ids": [1]}, "c3")]},
    ])
    events: list[str] = []
    agent = Agent(llm, tools, model="m", on_event=lambda k, p: events.append(k))
    result = await agent.run("sys", "task")
    assert seen == ["flink"]
    assert result.terminal_data == {"source_ids": [1]}
    assert result.tokens == 20 and result.steps == 2
    assert "tool_call" in events and "thought" in events
    tool_msgs = [m for m in llm.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "结果:flink"


async def test_agent_max_steps():
    async def noop(args):
        return ToolOutput("x")

    tools = ToolRegistry([Tool("noop", "", {"type": "object", "properties": {}}, noop)])
    llm = ScriptedLLM([{"tool_calls": [_call("noop", {})]}] * 2 + [{"content": "总结"}])
    result = await Agent(llm, tools, model="m", max_steps=2).run("s", "t")
    assert result.failure == "max_steps" and result.final_text == "总结"


async def test_agent_delivers_screenshots_after_tool_batch_and_releases_old_images():
    image_number = 0

    async def inspect(args):
        nonlocal image_number
        image_number += 1
        return ToolOutput(f"screen_id={image_number}", images=[f"data:image/jpeg;base64,IMAGE_{image_number}"])

    async def finish(args):
        return ToolOutput("done", terminal=True)

    tools = ToolRegistry([
        Tool("inspect", "", {}, inspect), Tool("finish", "", {}, finish),
    ])
    llm = ScriptedLLM([
        {"tool_calls": [_call("inspect", {}, "first"), _call("inspect", {}, "second")]},
        {"tool_calls": [_call("inspect", {}, "third")]},
        {"tool_calls": [_call("finish", {}, "last")]},
    ])
    await Agent(llm, tools, model="vision-model").run("system", "collect")
    messages = llm.calls[1]
    assert [message["role"] for message in messages[-3:]] == ["tool", "tool", "user"]
    images = [part["image_url"]["url"] for part in messages[-1]["content"] if part["type"] == "image_url"]
    assert images == ["data:image/jpeg;base64,IMAGE_1", "data:image/jpeg;base64,IMAGE_2"]
    latest_payload = json.dumps(llm.calls[2])
    assert "IMAGE_1" not in latest_payload and "IMAGE_2" not in latest_payload and "IMAGE_3" in latest_payload


def test_compact_and_json():
    msgs = [{"role": "tool", "content": "x" * 5000} for _ in range(6)]
    assert compact_old_tool_outputs(msgs, 10000) > 0
    assert len(msgs[0]["content"]) < 5000
    assert extract_json('说明```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('结果如下 {"a": [1,2]} 完毕') == {"a": [1, 2]}


def test_prompt_library_override():
    lib = PromptLibrary({"classify": "自定义 {{tree}}"})
    assert lib.render("classify", tree="T") == "自定义 T"
    assert "TL;DR" in lib.render("summarize", extra="")
    names = {item["name"] for item in lib.listing()}
    assert {"summarize", "classify", "optimize_prompt", "synthesize", "research_agent"} <= names


async def test_synthesize_chunks_long_multi_page_sources():
    from types import SimpleNamespace
    from app.core.runtime_settings import RuntimeSettings
    from app.services.llm_tasks import LLMTasks

    calls: list[tuple[str, str]] = []

    class FakeChatLLM:
        async def chat(self, system: str, user: str, *, model: str):
            calls.append((system, user))
            if "第 " in system or "分批" in system or "段" in system:
                # 返回带原文关键锚点的提炼结果，确认后续内容未丢失
                markers = [line for line in user.splitlines() if "UNIQUE_PAGE_" in line]
                return ChatResult({"content": "要点：" + " / ".join(markers)}, "stop", {"total_tokens": 50})
            return ChatResult({"content": "## TL;DR\n最终合并：" + user}, "stop", {"total_tokens": 80})

    settings = RuntimeSettings.model_validate({"llm": {"chunk_chars": 4000}})
    container = SimpleNamespace(settings=settings, llm=FakeChatLLM(), prompts=PromptLibrary())
    tasks = LLMTasks(container)  # type: ignore[arg-type]

    # 6 个分页，每页 2500 字（总计 15000 字 > chunk_chars * 2 = 8000）
    sources = [
        (i, f"长帖 第 {i} 页", f"https://forum.example.com/t/1?page={i}", f"正文开始 " + ("内容" * 1200) + f"\nUNIQUE_PAGE_{i}_END")
        for i in range(1, 7)
    ]
    progress: list[str] = []
    summary, tokens = await tasks.synthesize("抓全长帖并总结", "", sources, on_progress=progress.append)
    assert len(calls) >= 3  # 至少拆成 2 批提炼 + 1 次最终综合
    assert tokens >= 180
    assert any("分批" in msg or "分段" in msg for msg in progress)
    # 每一页末尾的锚点都必须保留，未被暴力截断丢弃
    for i in range(1, 7):
        assert f"UNIQUE_PAGE_{i}_END" in summary
