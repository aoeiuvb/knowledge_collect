"""版本快照：每次写入的文档目录完整复制到 data/history/<doc_id>/v<N>/。"""

from __future__ import annotations

import difflib
import shutil
from pathlib import Path


class VersionStore:
    def __init__(self, history_root: Path) -> None:
        self.root = Path(history_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, doc_id: int, version: int) -> Path:
        return self.root / str(doc_id) / f"v{version}"

    def snapshot(self, doc_id: int, version: int, src_dir: Path) -> str:
        dest = self.path(doc_id, version)
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_dir, dest)
        return dest.relative_to(self.root).as_posix()

    def files(self, doc_id: int, version: int) -> list[str]:
        base = self.path(doc_id, version)
        if not base.is_dir():
            return []
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())

    def read_text(self, doc_id: int, version: int, rel_file: str) -> str | None:
        path = (self.path(doc_id, version) / rel_file).resolve()
        if self.path(doc_id, version).resolve() not in path.parents or not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")

    def delete_all(self, doc_id: int) -> None:
        shutil.rmtree(self.root / str(doc_id), ignore_errors=True)


def unified_diff(a: str | None, b: str | None, a_label: str, b_label: str) -> str:
    lines = difflib.unified_diff(
        (a or "").splitlines(keepends=True),
        (b or "").splitlines(keepends=True),
        fromfile=a_label,
        tofile=b_label,
        n=3,
    )
    return "".join(lines)
