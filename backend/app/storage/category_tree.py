"""扫描知识库目录树（用于 LLM 归类与前端树形展示）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

IGNORED_DIRS = {"assets", "sources", "node_modules", "__pycache__"}


def is_doc_dir(path: Path) -> bool:
    """单篇知识文件夹：包含与文件夹同名的 .md。"""
    return (path / f"{path.name}.md").is_file()


def scan(root: Path, max_depth: int = 6) -> list[dict[str, Any]]:
    def walk(directory: Path, depth: int) -> list[dict[str, Any]]:
        if depth > max_depth:
            return []
        nodes: list[dict[str, Any]] = []
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            return []
        for child in entries:
            if not child.is_dir() or child.name.startswith(".") or child.name in IGNORED_DIRS:
                continue
            if is_doc_dir(child):
                continue
            children = walk(child, depth + 1)
            docs = sum(1 for c in child.iterdir() if c.is_dir() and is_doc_dir(c)) + sum(
                1 for c in child.iterdir() if c.is_file() and c.suffix == ".md"
            )
            nodes.append(
                {
                    "name": child.name,
                    "path": child.relative_to(root).as_posix(),
                    "children": children,
                    "doc_count": docs,
                    "total_docs": docs + sum(n["total_docs"] for n in children),
                }
            )
        return nodes

    if not root.is_dir():
        return []
    return walk(root, 1)


def render_text(tree: list[dict[str, Any]], max_depth: int = 4) -> str:
    lines: list[str] = []

    def emit(nodes: list[dict[str, Any]], depth: int) -> None:
        if depth > max_depth:
            return
        for node in nodes:
            suffix = f"  ({node['total_docs']} 篇)" if node["total_docs"] else ""
            lines.append("  " * (depth - 1) + node["path"] + suffix)
            emit(node["children"], depth + 1)

    emit(tree, 1)
    return "\n".join(lines) if lines else "（知识库为空，可自由新建目录）"
