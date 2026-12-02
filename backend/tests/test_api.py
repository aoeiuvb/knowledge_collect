from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import AppConfig
from app.db.base import Database
from app.llm.client import ChatResult
from app.main import build_services, create_app
from tests.conftest import ARTICLE_HTML, _Handler


class FakeLLM:
    """模拟全工具化 Agent 按 11 个原子工具自主编排工作流。"""

    def __init__(self) -> None:
        self.summaries = 0
        self.base = ""

    async def chat(self, system, user, *, model):
        self.summaries += 1
        return ChatResult(
            {"content": f"# 不应出现的标题\n\n## TL;DR\n这是第 {self.summaries} 次总结。\n\n## 核心要点\n- 要点"},
            "stop",
            {"total_tokens": 100},
        )

    async def complete_json(self, system, user, *, model):
        return {"category_path": "技术/测试", "title": "Flink 2.0 新特性解读", "tags": ["flink", "测试"]}, 50

    async def complete(self, messages, *, model, tools=None):
        user_ctx = messages[1]["content"]
        tool_msgs = [m["content"] for m in messages if m["role"] == "tool"]

        # 特殊场景：验证未调用终态工具时明确报错（不暗箱落盘）
        if "NO_TERMINAL_TOOL" in user_ctx:
            return ChatResult({"content": "我直接结束了，没有调保存工具"}, "stop", {"total_tokens": 10})

        # 提取目标 URL（若有）
        url_match = re.search(r"https?://\S+", user_ctx)
        has_existing_doc = "已有文档：" in user_ctx
        is_force = "force=True" in user_ctx

        # 场景 A：开放主题研究（无 URL）
        if not url_match:
            if not tool_msgs:
                return self._tool_call([("web_search", {"query": "flink 2.0"})], "先搜索")
            if len(tool_msgs) == 1:
                return self._tool_call(
                    [("fetch_url", {"url": self.base + "/article"}), ("fetch_url", {"url": self.base + "/missing"})],
                    "抓取候选页",
                )
            if not any("source_id=" in m for m in tool_msgs):
                return self._tool_call([("extract_content", {"raw_id": 1})], "提取正文")
            if not any("目录树" in m or "现有分类" in m for m in tool_msgs):
                return self._tool_call([("get_category_tree", {})], "查看目录树")
            if not any("summary_id=" in m for m in tool_msgs):
                return self._tool_call([("summarize_sources", {"source_ids": [1], "focus": "重点存算分离"})], "生成总结")
            return self._tool_call(
                [
                    (
                        "save_document",
                        {
                            "title": "Flink 2.0 资料汇总",
                            "category_path": "技术/测试",
                            "tags": ["flink", "汇总"],
                            "source_ids": [1],
                            "summary_id": 1,
                        },
                    )
                ],
                "入库保存",
            )

        target_url = url_match.group(0).rstrip("，。)")

        # 场景 B：非标 JSON → extract_content 返回结构诊断 → 自主写 run_python_transform → 直接 save_document
        if target_url.endswith("/custom.json"):
            if not tool_msgs:
                return self._tool_call([("fetch_url", {"url": target_url})], "抓取非标 JSON")
            if len(tool_msgs) == 1:
                return self._tool_call([("extract_content", {"raw_id": 1})], "尝试标准提取")
            if "run_python_transform" in tool_msgs[-1] and not any("自定义转换成功" in m for m in tool_msgs):
                script = (
                    'import json\n'
                    'd = json.loads(raws["1"]["text"])\n'
                    'md = "\\n\\n---\\n\\n".join(f"## {r[\'who\']}\\n\\n{r[\'blob\']}" for r in d["records_v2"])\n'
                    'output = {"title": d["headline"], "markdown": md}\n'
                )
                return self._tool_call([("run_python_transform", {"raw_ids": [1], "code": script})], "结构不匹配，自写脚本转换")
            m = re.search(r"source_id=(\d+)", tool_msgs[-1])
            sid = int(m.group(1)) if m else 2
            return self._tool_call(
                [
                    (
                        "save_document",
                        {
                            "title": "非标接口讨论整理",
                            "category_path": "技术/自定义",
                            "tags": ["json", "自定义脚本"],
                            "source_ids": [sid],
                            "summary_markdown": "## TL;DR\n由模型自写 Python 脚本解析非标 JSON 并直接总结。",
                            "include_html_snapshot": False,
                        },
                    )
                ],
                "跳过快照直接保存",
            )

        # 场景 C：普通链接或带分页长帖的全原子工具链
        fetched_urls = set(re.findall(r"URL：(https?://\S+)", "\n".join(tool_msgs)))
        raw_ids = [int(x) for x in re.findall(r"raw_id=(\d+)", "\n".join(tool_msgs))]
        extracted_raws = [int(x) for x in re.findall(r"from_raw_id=(\d+)", "\n".join(tool_msgs))]
        source_ids = sorted(set(int(x) for x in re.findall(r"source_id=(\d+)", "\n".join(tool_msgs))))

        if not raw_ids:
            return self._tool_call([("fetch_url", {"url": target_url})], "抓取目标链接")

        # 若有已抓取但尚未 extract 的 raw_id，先提取
        pending_raws = [rid for rid in raw_ids if rid not in extracted_raws]
        if pending_raws:
            return self._tool_call([("extract_content", {"raw_id": pending_raws[0]})], f"提取 raw_id={pending_raws[0]}")

        # 若提取结果带「分页线索：下一页 ->」且尚未抓过，则继续翻页
        for msg in tool_msgs:
            for line in msg.splitlines():
                if line.startswith("分页线索：下一页 -> "):
                    nxt = line.split("-> ", 1)[1].strip()
                    if nxt not in fetched_urls:
                        return self._tool_call([("fetch_url", {"url": nxt})], f"发现分页，抓取 {nxt}")

        # 若有旧文档且非强制更新，先调 check_unchanged；无变化则直接 mark_unchanged 结束
        if has_existing_doc and not is_force:
            if not any("changed=" in m for m in tool_msgs):
                return self._tool_call([("check_unchanged", {"source_ids": source_ids})], "检查内容是否变化")
            if any("changed=false" in m.lower() for m in tool_msgs):
                return self._tool_call([("mark_unchanged", {"reason": "内容哈希未变化"})], "内容未变化，跳过更新")

        # 本地化图片
        if not any("图片本地化完成" in m for m in tool_msgs):
            return self._tool_call([("localize_images", {"source_ids": source_ids})], "本地化图片")

        # 多分页时由智能体主动决策 merge_sources
        merged_id = None
        if len(source_ids) > 1:
            if not any("merged_id=" in m for m in tool_msgs):
                return self._tool_call(
                    [("merge_sources", {"source_ids": source_ids, "title": "长帖讨论：Agent 架构"})],
                    "合并连续分页原文",
                )
            mm = re.search(r"merged_id=(\d+)", "\n".join(tool_msgs))
            merged_id = int(mm.group(1)) if mm else None

        # 新文档先查目录树
        if not has_existing_doc and not any("现有分类目录树" in m for m in tool_msgs):
            return self._tool_call([("get_category_tree", {})], "查看知识库分类目录")

        # 调用 summarize_sources 生成总结
        if not any("summary_id=" in m for m in tool_msgs):
            return self._tool_call([("summarize_sources", {"source_ids": source_ids})], "调用总结工具")

        sm = re.search(r"summary_id=(\d+)", "\n".join(tool_msgs))
        summary_id = int(sm.group(1)) if sm else 1
        title = "长帖讨论：Agent 架构" if len(source_ids) > 1 else "Flink 2.0 新特性解读"
        args: dict = {
            "title": title,
            "category_path": "技术/测试",
            "tags": ["flink", "测试"],
            "source_ids": source_ids,
            "summary_id": summary_id,
            "include_html_snapshot": True,
        }
        if merged_id is not None:
            args["merged_id"] = merged_id
        return self._tool_call([("save_document", args)], "保存到知识库")

    @staticmethod
    def _tool_call(calls: list[tuple[str, dict]], thought: str) -> ChatResult:
        msg = {
            "content": thought,
            "tool_calls": [
                {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                for i, (n, a) in enumerate(calls)
            ],
        }
        return ChatResult(msg, "tool_calls", {"total_tokens": 10})

    async def stream(self, messages, *, model):
        for part in ["## 目标\n收集", "资料\n<!-- 改动说明 -->\n", "- 增加结构"]:
            yield part

    async def list_models(self):
        return ["fake-model"]

    async def close(self):
        pass


class FakeSearch:
    async def search(self, query, max_results=6):
        return {
            "ok": True,
            "provider": "fake",
            "query": query,
            "results": [{"title": "Flink", "url": "https://x", "snippet": "s", "published_date": ""}],
        }

    async def close(self):
        pass


@pytest.fixture()
def client(tmp_path: Path, http_server):
    base, _ = http_server
    config = AppConfig.model_validate(
        {
            "storage": {"knowledge_root": str(tmp_path / "知识"), "data_dir": str(tmp_path / "data")},
            "defaults": {"fetch": {"domain_interval_min": 0, "domain_interval_max": 0, "allow_private_hosts": True}},
        }
    )
    fake_llm = FakeLLM()
    fake_llm.base = base

    async def factory(cfg):
        services = await build_services(cfg)
        services.container.llm = fake_llm
        services.container.search = FakeSearch()
        return services

    app = create_app(config, services_factory=factory)
    with TestClient(app) as c:
        c.base = base  # type: ignore[attr-defined]
        c.root = tmp_path / "知识"  # type: ignore[attr-defined]
        yield c


def wait_run(client: TestClient, run_id: int, timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.1)
    raise AssertionError(f"run {run_id} 超时：{run}")


def test_single_link_agent_lifecycle(client: TestClient):
    """单链接走全原子工具流：抓取→提取→本地化→查目录→总结→入库，重跑走 check_unchanged→mark_unchanged。"""
    base, root = client.base, client.root
    resp = client.post("/api/collect/quick", json={"input": base + "/article"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "task" and len(body["items"]) == 1
    task = body["items"][0]

    run = wait_run(client, task["run_id"])
    assert run["status"] == "success", run
    doc_id = run["document_id"]

    doc_dir = root / "技术/测试/Flink 2.0 新特性解读"
    summary = (doc_dir / "Flink 2.0 新特性解读.md").read_text()
    assert summary.startswith("---\n") and "\n# Flink 2.0 新特性解读\n" in summary
    assert "不应出现的标题" not in summary
    assert (doc_dir / "原文.md").read_text().count("存算分离") >= 1
    assert "<base href=" in (doc_dir / "原文.html").read_text()
    assets = list((doc_dir / "assets").iterdir())
    assert len(assets) == 1 and assets[0].suffix == ".png"
    assert "](assets/" in (doc_dir / "原文.md").read_text()

    detail = client.get(f"/api/documents/{doc_id}").json()
    assert detail["version"] == 1 and detail["has_html"] and detail["task_id"] == task["id"]
    assert client.get(f"/api/documents/{doc_id}/file", params={"path": assets[0].relative_to(doc_dir).as_posix()}).status_code == 200
    assert client.get(f"/api/documents/{doc_id}/file", params={"path": "../../../etc/passwd"}).status_code == 400

    # 未变化 → 智能体调用 check_unchanged + mark_unchanged 跳过总结
    run2 = wait_run(client, client.post(f"/api/tasks/{task['id']}/run").json()["id"])
    assert run2["status"] == "unchanged", run2

    # 内容变化 → v2
    _Handler.routes["/article"] = (
        200,
        "text/html; charset=utf-8",
        ARTICLE_HTML.replace("物化表", "物化表（新增段落内容）").encode(),
        {},
    )
    try:
        run3 = wait_run(client, client.post(f"/api/tasks/{task['id']}/run").json()["id"])
    finally:
        _Handler.routes["/article"] = (200, "text/html; charset=utf-8", ARTICLE_HTML.encode(), {})
    assert run3["status"] == "success", run3
    detail = client.get(f"/api/documents/{doc_id}").json()
    assert detail["version"] == 2 and len(detail["versions"]) == 2

    diff = client.get(f"/api/documents/{doc_id}/diff", params={"a": 1, "b": 2, "file": "raw"}).json()
    assert "+" in diff["diff"] and "新增段落内容" in diff["diff"]

    # 回滚 → v3
    rolled = client.post(f"/api/documents/{doc_id}/rollback", params={"version": 1}).json()
    assert rolled["version"] == 3
    assert "新增段落内容" not in (doc_dir / "原文.md").read_text()

    # 搜索 / 移动 / 删除
    assert client.get("/api/documents", params={"q": "第 1 次总结"}).json()["total"] == 1
    moved = client.post(f"/api/documents/{doc_id}/move", json={"category_path": "技术/流计算", "title": "Flink 二点零"}).json()
    assert moved["dir_path"] == "技术/流计算/Flink 二点零"
    assert client.delete(f"/api/documents/{doc_id}", params={"delete_files": True}).json()["ok"]


def test_paginated_thread_agent_fetches_and_merges(client: TestClient):
    """带分页长帖：智能体自主翻页并决策调用 merge_sources 生成合并原文与快照。"""
    base = client.base
    resp = client.post("/api/tasks", json={"prompt": base + "/thread?page=1", "run_now": True})
    assert resp.status_code == 200, resp.text
    run = wait_run(client, resp.json()["run_id"])
    assert run["status"] == "success", run

    detail = client.get(f"/api/documents/{run['document_id']}").json()
    assert len(detail["sources"]) == 2
    assert detail["has_raw"] is True and detail["has_html"] is True
    merged_md = client.get(f"/api/documents/{run['document_id']}/text", params={"path": "原文.md"}).text
    merged_html = client.get(f"/api/documents/{run['document_id']}/text", params={"path": "原文.html"}).text
    assert "第一页的主贴内容" in merged_md and "第二页第四楼" in merged_md
    assert "第一页的主贴内容" in merged_html and "第二页第四楼" in merged_html


def test_custom_json_transformed_by_agent_python_script(client: TestClient):
    """非标准 JSON：extract_content 给出诊断后，智能体自主写 run_python_transform 脚本转换并跳过 HTML 快照落盘。"""
    base = client.base
    resp = client.post("/api/tasks", json={"prompt": base + "/custom.json", "run_now": True})
    assert resp.status_code == 200, resp.text
    run = wait_run(client, resp.json()["run_id"])
    assert run["status"] == "success", run

    detail = client.get(f"/api/documents/{run['document_id']}").json()
    assert detail["title"] == "非标接口讨论整理"
    assert detail["category_path"] == "技术/自定义"
    assert detail["has_raw"] is True and detail["has_html"] is False
    assert "由模型自写 Python 脚本解析非标 JSON" in detail["summary"]
    raw_md = client.get(f"/api/documents/{run['document_id']}/text", params={"path": "原文.md"}).text
    assert "## Alice" in raw_md and "第一条非常规字段正文" in raw_md
    assert "## Bob" in raw_md and "第二条非常规字段正文" in raw_md


def test_agent_without_terminal_tool_fails_explicitly(client: TestClient):
    """智能体未调用 save_document 或 mark_unchanged 时，任务必须明确报错失败，不做暗箱落盘。"""
    resp = client.post("/api/tasks", json={"prompt": "NO_TERMINAL_TOOL 测试未调用终态工具", "run_now": True})
    assert resp.status_code == 200
    run = wait_run(client, resp.json()["run_id"])
    assert run["status"] == "failed"
    assert run["document_id"] is None
    assert run["error"] and "save_document" in run["error"]


def test_multiline_urls_and_topic_research(client: TestClient):
    base = client.base
    text = f"{base}/article\n{base}/thread?page=1\n{base}/article"
    resp = client.post("/api/collect/quick", json={"input": text})
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "task" and len(body["items"]) == 2
    for item in body["items"]:
        assert wait_run(client, item["run_id"])["status"] == "success"

    resp2 = client.post("/api/tasks", json={"prompt": "收集 Flink 2.0 新特性资料", "run_now": True})
    run2 = wait_run(client, resp2.json()["run_id"])
    assert run2["status"] == "success", run2
    detail = client.get(f"/api/documents/{run2['document_id']}").json()
    assert detail["title"] == "Flink 2.0 资料汇总"


@pytest.mark.asyncio
async def test_legacy_sources_migrated_on_db_init(tmp_path: Path):
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE documents (
            id INTEGER PRIMARY KEY, kind VARCHAR(16), title VARCHAR(512), category_path VARCHAR(512),
            dir_path VARCHAR(1024) UNIQUE, source_url VARCHAR(2048), content_hash VARCHAR(80),
            version INTEGER DEFAULT 1, tags JSON, engine VARCHAR(16), excerpt TEXT,
            created_at DATETIME, updated_at DATETIME
        );
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY, url VARCHAR(2048) UNIQUE, title VARCHAR(512), category_path VARCHAR(512),
            category_locked BOOLEAN DEFAULT 0, fetch_mode VARCHAR(16) DEFAULT 'auto',
            proxy_mode VARCHAR(16) DEFAULT 'auto', summary_hint TEXT, schedule JSON, enabled BOOLEAN DEFAULT 1,
            last_status VARCHAR(16), last_error TEXT, last_run_at DATETIME, document_id INTEGER,
            created_at DATETIME, updated_at DATETIME
        );
        CREATE TABLE prompt_tasks (
            id INTEGER PRIMARY KEY, name VARCHAR(256), prompt TEXT, optimized_prompt TEXT,
            use_optimized BOOLEAN DEFAULT 0, max_sources INTEGER DEFAULT 8, max_steps INTEGER DEFAULT 30,
            category_path VARCHAR(512), schedule JSON, enabled BOOLEAN DEFAULT 1,
            last_status VARCHAR(16), last_error TEXT, last_run_at DATETIME, document_id INTEGER,
            created_at DATETIME, updated_at DATETIME
        );
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY, target_type VARCHAR(16), target_id INTEGER, target_label VARCHAR(1024),
            trigger VARCHAR(16), force BOOLEAN, status VARCHAR(16), stage VARCHAR(32), progress INTEGER,
            events JSON, document_id INTEGER, tokens INTEGER, error TEXT,
            created_at DATETIME, started_at DATETIME, ended_at DATETIME
        );
        INSERT INTO documents (id, kind, title, category_path, dir_path, source_url, content_hash, version, tags)
        VALUES (1, 'link', '旧链接文章', '技术/测试', '技术/测试/旧链接文章', 'https://example.com/old', 'h1', 1, '[]');
        INSERT INTO sources (id, url, title, category_path, fetch_mode, proxy_mode, summary_hint, enabled, last_status, document_id)
        VALUES (1, 'https://example.com/old', '旧链接文章', '技术/测试', 'browser', 'direct', '重点看性能', 1, 'success', 1);
        INSERT INTO runs (id, target_type, target_id, target_label, trigger, force, status, progress, events, document_id, tokens)
        VALUES (10, 'source', 1, '旧链接文章', 'manual', 0, 'success', 100, '[]', 1, 123);
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_file)
    await db.init()
    await db.init()
    await db.close()

    conn = sqlite3.connect(db_file)
    tasks = conn.execute("SELECT id, name, prompt, fetch_mode, proxy_mode, document_id FROM prompt_tasks").fetchall()
    remaining = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    run_row = conn.execute("SELECT target_type, target_id FROM runs WHERE id = 10").fetchone()
    conn.close()
    assert remaining == 0 and len(tasks) == 1
    assert run_row == ("task", tasks[0][0])


@pytest.mark.asyncio
async def test_extract_content_offset_reads_cache_without_refetch():
    """extract_content 支持正数/负数 offset 续读长文本与 inspect 探查原始结构，不重复抓网。"""
    from types import SimpleNamespace
    from app.core.runtime_settings import RuntimeSettings
    from app.fetcher.base import FetchResult
    from app.llm.prompts import PromptLibrary
    from app.services.agent_tools import build_agent_tools
    from app.services.agent_workspace import AgentWorkspace

    fetch_calls: list[str] = []
    long_text = "HEAD_ANCHOR " + ("正文段落" * 3000) + " TAIL_ANCHOR_XYZ"

    class _FakeFetcher:
        async def fetch(self, url, **kwargs):
            fetch_calls.append(url)
            return FetchResult(url, url, 200, "text/plain; charset=utf-8", long_text.encode(), long_text, "http")

    class _DummyCtx:
        allow_manual_verify = False
        run_id = 1

        def log(self, *args, **kwargs):
            pass

        async def set_stage(self, *args, **kwargs):
            pass

        def add_tokens(self, *args, **kwargs):
            pass

    container = SimpleNamespace(
        settings=RuntimeSettings(),
        fetcher=_FakeFetcher(),
        search=None,
        llm=None,
        prompts=PromptLibrary(),
        store=None,
        versions=None,
        db=None,
    )
    ws = AgentWorkspace(task_id=1, prompt="https://example.com/long", force=False, max_sources=20)
    tools = build_agent_tools(container, _DummyCtx(), ws, llm_tasks=None, writer=None)  # type: ignore[arg-type]

    r_out = await tools.dispatch("fetch_url", json.dumps({"url": "https://example.com/long"}))
    assert "raw_id=1" in r_out.content and len(fetch_calls) == 1

    e1 = await tools.dispatch("extract_content", json.dumps({"raw_id": 1}))
    assert "HEAD_ANCHOR" in e1.content and "TAIL_ANCHOR_XYZ" not in e1.content and "offset=" in e1.content

    e_tail = await tools.dispatch("extract_content", json.dumps({"raw_id": 1, "offset": -500}))
    assert "TAIL_ANCHOR_XYZ" in e_tail.content
    assert len(fetch_calls) == 1 and len(ws.sources) == 1

    insp = await tools.dispatch("extract_content", json.dumps({"raw_id": 1, "format": "inspect", "offset": -200}))
    assert "TAIL_ANCHOR_XYZ" in insp.content
    assert len(ws.sources) == 1  # inspect 不新增 source_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("trigger", "setting", "manual_allowed"),
    [("manual", None, False), ("manual", True, True), ("schedule", True, False)],
)
async def test_fetch_tool_reports_persistent_verification_and_continues(trigger, setting, manual_allowed, monkeypatch):
    from types import SimpleNamespace

    from app.core.runtime_settings import RuntimeSettings
    from app.fetcher.base import FetchError, FetchResult
    from app.services.agent_tools import build_agent_tools
    from app.services.agent_workspace import AgentWorkspace
    from app.services.run_context import RunContext

    protected_url = "https://example.com/protected"
    public_url = "https://example.com/public"
    calls = []

    async def fetch(url, **kwargs):
        calls.append((url, kwargs["allow_manual_verify"]))
        if url == protected_url:
            raise FetchError("challenge", "目标站点仍需人机验证。", 403)
        return FetchResult(url, url, 200, "text/plain", b"public", "public", "http")

    settings = RuntimeSettings()
    if setting is not None:
        settings.fetch.manual_verify_enabled = setting
    ctx = RunContext(None, None, 1, "task", 1, trigger=trigger)
    monkeypatch.setattr(ctx, "log", lambda *args, **kwargs: None)
    container = SimpleNamespace(settings=settings, fetcher=SimpleNamespace(fetch=fetch))
    ws = AgentWorkspace(task_id=1, prompt=protected_url, force=False, max_sources=20)
    tools = build_agent_tools(container, ctx, ws, llm_tasks=None, writer=None)

    first = await tools.dispatch("fetch_url", json.dumps({"url": protected_url}))
    second = await tools.dispatch("fetch_url", json.dumps({"url": protected_url, "engine": "browser"}))
    public = await tools.dispatch("fetch_url", json.dumps({"url": public_url}))

    assert "人工验证" in first.content and second.content == first.content
    assert "raw_id=1" in public.content and len(ws.raws) == 1
    assert calls == [(protected_url, manual_allowed), (public_url, manual_allowed)]


@pytest.mark.asyncio
async def test_live_run_returns_full_in_progress_log_history(tmp_path: Path):
    """进行中的联网研究任务在未切换阶段或结束前，GET /api/runs/{id} 应返回完整实时日志历史与递增 seq。"""
    import asyncio
    from app.services.run_context import RunOutcome

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_research_handler(ctx, target_id, force):
        await ctx.set_stage("research", 10, "开始研究")
        ctx.log("搜索：Flink 2.0")
        ctx.log("思考：正在对比多篇文章")
        ctx.log("调用 fetch_url：https://example.com", level="debug")
        ctx.add_tokens(321)
        ctx.bump_progress(42)
        started.set()
        await release.wait()
        return RunOutcome("success", None, "研究完成")

    cfg = AppConfig(knowledge_root=tmp_path / "知识", data_dir=tmp_path / "data")
    services = await build_services(cfg, task_handler=slow_research_handler)
    await services.queue.start()
    try:
        task = await services.targets.create_task({"name": "长研究", "prompt": "研究 Flink 2.0"})
        run = await services.queue.submit("task", task["id"], label=task["name"])
        await asyncio.wait_for(started.wait(), timeout=5)

        # 任务仍在运行中且未切换阶段，打开运行详情应能拉到全部历史日志（而非仅第 1 条）
        live_detail = await services.targets.get_run(run.id)
        msgs = [e["message"] for e in live_detail["events"]]
        assert "开始研究" in msgs
        assert "搜索：Flink 2.0" in msgs
        assert "思考：正在对比多篇文章" in msgs
        assert "调用 fetch_url：https://example.com" in msgs
        assert live_detail["tokens"] == 321
        assert live_detail["progress"] == 42
        seqs = [e.get("seq") for e in live_detail["events"]]
        assert all(isinstance(s, int) for s in seqs) and seqs == sorted(seqs)

        release.set()
        for _ in range(50):
            done = await services.targets.get_run(run.id)
            if done["status"] == "success":
                break
            await asyncio.sleep(0.05)
        assert done["status"] == "success"
        assert len(done["events"]) >= 5
    finally:
        await services.queue.stop()
        await services.container.close()
        await services.container.db.close()


def test_task_schema_accepts_higher_limits():
    """步数上限与来源/分页上限调大后，创建/批量创建/更新接口模型应接受更高上限。"""
    from app.api.schemas import TaskBatchCreate, TaskCreate, TaskUpdate

    c = TaskCreate(prompt="研究主题", max_sources=200, max_steps=300)
    b = TaskBatchCreate(input="https://example.com", max_sources=500, max_steps=500)
    u = TaskUpdate(max_sources=300, max_steps=400)
    assert c.max_sources == 200 and c.max_steps == 300
    assert b.max_sources == 500 and b.max_steps == 500
    assert u.max_sources == 300 and u.max_steps == 400
