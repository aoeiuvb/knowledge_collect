from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.storage.bundle import DocumentBundle, RawPage, parse_front_matter, front_matter
from app.storage.category_tree import render_text, scan
from app.storage.git_sync import GitSync
from app.storage.knowledge_store import KnowledgeStore, StorageError, sanitize_category, sanitize_name
from app.storage.versioning import VersionStore, unified_diff


def test_sanitize():
    assert sanitize_name('Flink 2.0: 新特性/解读?') == "Flink 2.0 新特性 解读"
    assert sanitize_name("  ...  ") == "未命名"
    assert sanitize_category("../技术//大数据/./Flink") == "技术/大数据/Flink"
    assert sanitize_category("") == "其他"


def test_store_write_conflict_move_delete(tmp_path: Path):
    store = KnowledgeStore(tmp_path)
    rel = store.plan_dir("技术/大数据", "Flink 2.0 新特性")
    assert rel == "技术/大数据/Flink 2.0 新特性"
    bundle = DocumentBundle("# 总结", RawPage("# 原文", "<html></html>", {"assets/a.png": b"png"}))
    store.write_bundle(rel, bundle.files(store.summary_filename(rel)))
    assert sorted(store.list_files(rel)) == ["Flink 2.0 新特性.md", "assets/a.png", "原文.html", "原文.md"]
    assert store.plan_dir("技术/大数据", "Flink 2.0 新特性").endswith("Flink 2.0 新特性 (2)")

    # 覆盖写入是原子替换
    store.write_bundle(rel, {"Flink 2.0 新特性.md": "# v2"})
    assert store.list_files(rel) == ["Flink 2.0 新特性.md"]

    tree = scan(tmp_path)
    assert tree[0]["name"] == "技术" and tree[0]["total_docs"] == 1
    assert "技术/大数据" in render_text(tree)

    new_rel = store.move(rel, "技术/流计算", "Flink 二点零")
    assert new_rel == "技术/流计算/Flink 二点零"
    assert store.list_files(new_rel) == ["Flink 二点零.md"]
    assert not (tmp_path / "技术/大数据").exists()  # 空目录被清理

    with pytest.raises(StorageError):
        store.resolve("../../etc/passwd")
    store.delete(new_rel)
    assert not (tmp_path / "技术").exists()


def test_front_matter_roundtrip():
    text = front_matter({"title": "标题", "tags": ["a", "b"], "empty": None}) + "# 正文"
    meta, body = parse_front_matter(text)
    assert meta == {"title": "标题", "tags": ["a", "b"]}
    assert body == "# 正文"


def test_versions(tmp_path: Path):
    src = tmp_path / "doc"
    src.mkdir()
    (src / "a.md").write_text("line1\n")
    vs = VersionStore(tmp_path / "history")
    vs.snapshot(1, 1, src)
    (src / "a.md").write_text("line1\nline2\n")
    vs.snapshot(1, 2, src)
    diff = unified_diff(vs.read_text(1, 1, "a.md"), vs.read_text(1, 2, "a.md"), "v1", "v2")
    assert "+line2" in diff
    assert vs.read_text(1, 1, "../../x") is None


async def test_git_only_commits_own_paths(tmp_path: Path):
    repo = tmp_path / "docs"
    (repo / "知识").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (repo / "other.md").write_text("base")
    run("add", "other.md")
    run("commit", "-qm", "init")
    # 用户自己的未提交改动（含已暂存）
    (repo / "other.md").write_text("user change")
    (repo / "staged.md").write_text("staged by user")
    run("add", "staged.md")

    store = KnowledgeStore(repo / "知识")
    rel = store.plan_dir("技术", "文档")
    store.write_bundle(rel, {"文档.md": "# 文档"})
    git = GitSync(repo / "知识", enabled=True)
    msg = await git.commit([rel], "知识采集: 文档 v1")
    assert msg and msg.startswith("已提交")

    files = subprocess.run(["git", "-c", "core.quotepath=off", "show", "--name-only", "--pretty=", "HEAD"], cwd=repo, capture_output=True, text=True).stdout
    assert "知识/技术/文档/文档.md" in files
    assert "other.md" not in files and "staged.md" not in files
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    assert " M other.md" in status and "A  staged.md" in status

    # 移动后提交需同时记录删除
    new_rel = store.move(rel, "技术/新", None)
    msg = await git.commit([rel, new_rel], "移动")
    assert msg and msg.startswith("已提交")
    assert await GitSync(repo / "知识", enabled=False).commit([new_rel], "x") is None
