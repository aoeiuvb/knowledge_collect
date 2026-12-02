"""知识库文件写入：路径规划、名称清洗、原子替换、移动与删除。"""

from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Mapping

_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class StorageError(Exception):
    pass


def sanitize_name(name: str, max_len: int = 80) -> str:
    cleaned = _INVALID.sub(" ", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    return cleaned or "未命名"


def sanitize_category(path: str | None, max_depth: int = 5) -> str:
    parts = []
    for part in re.split(r"[/\\]+", path or ""):
        part = part.strip()
        if not part or part in (".", ".."):
            continue
        parts.append(sanitize_name(part, 40))
    return "/".join(parts[:max_depth]) or "其他"


class KnowledgeStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def resolve(self, rel: str) -> Path:
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise StorageError(f"路径越界：{rel}")
        return target

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def plan_dir(self, category_path: str, title: str) -> str:
        """为新文档规划目录（相对知识根）。同名冲突时追加 (2)、(3)…"""
        category = sanitize_category(category_path)
        base = sanitize_name(title)
        name, n = base, 2
        while self.resolve(f"{category}/{name}").exists():
            name = f"{base} ({n})"
            n += 1
        return f"{category}/{name}"

    @staticmethod
    def summary_filename(rel_dir: str) -> str:
        return Path(rel_dir).name + ".md"

    def write_bundle(self, rel_dir: str, files: Mapping[str, bytes | str]) -> Path:
        """原子写入整个文档目录：先写临时目录，再替换旧目录。"""
        target = self.resolve(rel_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".tmp-{uuid.uuid4().hex[:8]}"
        tmp.mkdir()
        try:
            for rel_file, content in files.items():
                dest = (tmp / rel_file).resolve()
                if tmp.resolve() not in dest.parents:
                    raise StorageError(f"文件路径越界：{rel_file}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                data = content.encode("utf-8") if isinstance(content, str) else content
                dest.write_bytes(data)
            old = None
            if target.exists():
                old = target.parent / f".old-{uuid.uuid4().hex[:8]}"
                os.replace(target, old)
            os.replace(tmp, target)
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return target

    def read_text(self, rel_dir: str, rel_file: str) -> str:
        path = self.resolve(f"{rel_dir}/{rel_file}")
        if not path.is_file():
            raise FileNotFoundError(rel_file)
        return path.read_text(encoding="utf-8", errors="replace")

    def list_files(self, rel_dir: str) -> list[str]:
        base = self.resolve(rel_dir)
        if not base.is_dir():
            return []
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())

    def move(self, rel_dir: str, new_category: str, new_name: str | None = None) -> str:
        src = self.resolve(rel_dir)
        if not src.is_dir():
            raise StorageError(f"文档目录不存在：{rel_dir}")
        old_name = src.name
        name = sanitize_name(new_name) if new_name else old_name
        category = sanitize_category(new_category)
        dest_rel = f"{category}/{name}"
        if dest_rel == rel_dir:
            return rel_dir
        dest = self.resolve(dest_rel)
        if dest.exists():
            dest_rel = self.plan_dir(category, name)
            dest = self.resolve(dest_rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        old_summary = dest / f"{old_name}.md"
        if old_summary.exists() and dest.name != old_name:
            old_summary.rename(dest / f"{dest.name}.md")
        self._prune_empty(src.parent)
        return dest_rel

    def delete(self, rel_dir: str) -> None:
        target = self.resolve(rel_dir)
        if target == self.root:
            raise StorageError("不能删除知识库根目录")
        if target.exists():
            shutil.rmtree(target)
        self._prune_empty(target.parent)

    def _prune_empty(self, directory: Path) -> None:
        """向上清理空目录（不越过根目录）。"""
        current = directory.resolve()
        while current != self.root and self.root in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
