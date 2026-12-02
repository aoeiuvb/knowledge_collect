"""统一采集智能体薄调度层：准备会话上下文与原子工具，由 Agent 自主编排并调用终态工具落盘。"""

from __future__ import annotations

from datetime import date

from app.core.container import Container
from app.db.models import CollectTask, Document
from app.llm.agent import Agent
from app.services.agent_tools import build_agent_tools
from app.services.agent_workspace import AgentWorkspace
from app.services.document_writer import DocumentWriter
from app.services.llm_tasks import LLMTasks
from app.services.run_context import CollectError, RunContext, RunOutcome


class AgentCollectService:
    def __init__(self, container: Container) -> None:
        self.c = container
        self.llm = LLMTasks(container)
        self.writer = DocumentWriter(container)

    async def run(self, ctx: RunContext, task_id: int, force: bool) -> RunOutcome:
        async with self.c.db.session() as s:
            task = await s.get(CollectTask, task_id)
            if task is None:
                raise CollectError("采集任务不存在")
            doc = await s.get(Document, task.document_id) if task.document_id else None
            prompt = task.optimized_prompt if task.use_optimized and task.optimized_prompt else task.prompt
            max_sources = task.max_sources
            max_steps = max(task.max_steps, 12)
            fetch_mode = task.fetch_mode or "auto"
            proxy_mode = task.proxy_mode or "auto"
            preset_category = task.category_path

        await ctx.set_stage("research", 10, "智能体开始自主执行采集任务")
        ws = AgentWorkspace(
            task_id=task_id,
            prompt=prompt,
            force=force,
            max_sources=max_sources,
            existing_doc_id=doc.id if doc else None,
            existing_content_hash=doc.content_hash if doc else None,
            existing_category=doc.category_path if doc else None,
            existing_title=doc.title if doc else None,
            existing_tags=list(doc.tags or []) if doc else [],
            preset_category=preset_category,
            default_fetch_mode=fetch_mode,
            default_proxy_mode=proxy_mode,
        )

        def on_agent_event(kind: str, payload: dict) -> None:
            if kind == "thought":
                ctx.log(f"思考：{payload['content'][:500]}")
            elif kind == "tool_call":
                ctx.log(f"调用 {payload['tool']}：{payload['arguments'][:300]}", level="debug")
            elif kind == "model":
                ctx.add_tokens(payload["tokens"])
                ctx.log(
                    f"第 {payload['step']} 步模型响应：{payload['elapsed']}s · {payload['tokens']} tokens",
                    level="debug",
                )
                ctx.bump_progress(min(85, 10 + int(75 * payload["step"] / max(max_steps, 1))))

        tools = build_agent_tools(self.c, ctx, ws, llm_tasks=self.llm, writer=self.writer)
        agent = Agent(
            self.c.llm,
            tools,
            model=self.c.settings.models.agent,
            max_steps=max_steps,
            on_event=on_agent_event,
        )
        system = self.c.prompts.render("research_agent", today=date.today().isoformat(), max_sources=max_sources)
        user_task = self._build_user_context(ws)
        try:
            result = await agent.run(system, user_task)
        finally:
            await ws.close_browser_sessions()
        ctx.log(
            f"智能体结束：{result.steps} 步，原始响应 {len(ws.raws)} 个，整理来源 {len(ws.sources)} 个"
            + (f"（{result.failure}）" if result.failure else "")
        )

        outcome = (result.terminal_data or {}).get("outcome")
        if not isinstance(outcome, RunOutcome):
            if not ws.raws and ws.verification_failures:
                links = "、".join(list(ws.verification_failures)[:3])
                raise CollectError(f"未取得可用页面，以下链接需要人工验证：{links}")
            detail = f"（{result.failure}）" if result.failure else ""
            raise CollectError(f"智能体结束时未调用 save_document 或 mark_unchanged 完成任务{detail}")
        return outcome

    @staticmethod
    def _build_user_context(ws: AgentWorkspace) -> str:
        lines = [
            f"## 采集任务要求\n{ws.prompt.strip()}",
            "",
            "## 运行上下文",
            f"- task_id={ws.task_id} · force={ws.force} · max_sources={ws.max_sources}",
            f"- 默认抓取策略：engine={ws.default_fetch_mode} · proxy_mode={ws.default_proxy_mode}",
        ]
        if ws.preset_category:
            lines.append(f"- 预设分类目录：{ws.preset_category}")
        if ws.existing_doc_id is not None:
            lines.append(
                f"- 已有文档：document_id={ws.existing_doc_id}，标题「{ws.existing_title}」，"
                f"分类「{ws.existing_category}」，标签={ws.existing_tags}"
            )
        else:
            lines.append("- 已有文档：无（本次为首次新建入库）")
        return "\n".join(lines)
