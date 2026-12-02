"""Git 选择性提交：只 add/commit 本次涉及的路径，绝不 add -A 整个仓库，不 push。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class GitSync:
    def __init__(self, knowledge_root: Path, enabled: bool) -> None:
        self.knowledge_root = Path(knowledge_root).resolve()
        self.enabled = enabled

    async def _git(self, *args: str, cwd: Path) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            "git", *args, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        out, err = await proc.communicate()
        return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    async def repo_root(self) -> Path | None:
        if not self.knowledge_root.exists():
            return None
        code, out, _ = await self._git("rev-parse", "--show-toplevel", cwd=self.knowledge_root)
        return Path(out.strip()).resolve() if code == 0 and out.strip() else None

    async def commit(self, rel_paths: list[str], message: str) -> str | None:
        """rel_paths 相对知识根目录。返回提交结果说明；未启用或失败返回 None/警告文本。"""
        if not self.enabled or not rel_paths:
            return None
        root = await self.repo_root()
        if root is None:
            return "知识库目录不在 git 仓库中，跳过提交"
        if (root / ".git" / "index.lock").exists():
            return "git index 被锁定，跳过提交"
        pathspecs = sorted({(self.knowledge_root / p).resolve().relative_to(root).as_posix() for p in rel_paths})
        # -A 仅作用于指定 pathspec，用于同时记录删除/移动
        code, _, err = await self._git("add", "-A", "--", *pathspecs, cwd=root)
        if code != 0:
            log.warning("git add 失败：%s", err)
            return f"git add 失败：{err.strip()[:200]}"
        code, out, err = await self._git("diff", "--cached", "--name-only", "-z", "--", *pathspecs, cwd=root)
        names = [n for n in out.split("\0") if n]
        if not names:
            return "无变更需要提交"
        code, _, err = await self._git("commit", "-m", message, "--only", "--", *names, cwd=root)
        if code != 0:
            log.warning("git commit 失败：%s", err)
            return f"git commit 失败：{err.strip()[:200]}"
        return f"已提交 {len(names)} 个文件"
