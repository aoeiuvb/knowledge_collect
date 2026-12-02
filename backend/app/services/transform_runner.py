"""隔离 Python 转换执行器：支持无卷断网 Sidecar 模式与本地 PEP 578 审计钩子回退模式。

- Docker 部署时通过 KC_TRANSFORM_RUNNER_URL 调用独立的无卷断网 sidecar（OS 内核级隔离）；
- 本地开发（无 sidecar）时回退为独立子进程 + CPython sys.addaudithook 白名单隔离（禁外部文件、禁网络、禁子进程）+ 硬超时与内存上限；
- 也可通过 `python -m app.services.transform_runner` 直接作为 sidecar HTTP 服务启动。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_TIMEOUT_SECONDS = 30.0
MAX_OUTPUT_CHARS = 3000


@dataclass
class TransformResult:
    ok: bool
    output: dict[str, Any] | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None


_HARNESS_SCRIPT = r'''
import io
import json
import os
import resource
import sys
import traceback
from contextlib import redirect_stdout
from pathlib import Path

# 提前导入常用安全解析库（在开启严格审计钩子前加载，避免导入阶段扫描无关目录）
import datetime  # noqa: F401
import html  # noqa: F401
import math  # noqa: F401
import re  # noqa: F401
import urllib.parse  # noqa: F401

try:
    import bs4  # noqa: F401
    from bs4 import BeautifulSoup  # noqa: F401
except Exception:
    pass

try:
    import markdownify  # noqa: F401
except Exception:
    pass

try:
    import lxml  # noqa: F401
except Exception:
    pass

JOB_DIR = Path(sys.argv[1]).resolve()
INPUT_PATH = JOB_DIR / "input.json"
OUTPUT_PATH = JOB_DIR / "output.json"

payload = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
raws = payload.get("raws") or {}
sources = payload.get("sources") or {}
user_code = str(payload.get("code") or "")
timeout_sec = int(max(2, min(35, float(payload.get("timeout_seconds") or 15))))

# 资源硬限额（CPU 与虚拟内存）
try:
    resource.setrlimit(resource.RLIMIT_CPU, (timeout_sec, timeout_sec))
except Exception:
    pass
try:
    mem_bytes = 768 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
except Exception:
    pass

# 构建只读路径白名单（仅允许 Python 运行时库 + 当前一次性 JOB_DIR）
_RO_PREFIXES = tuple(
    str(Path(p).resolve())
    for p in {
        sys.prefix,
        sys.base_prefix,
        sys.exec_prefix,
        sys.base_exec_prefix,
        "/usr/lib",
        "/usr/local/lib",
        "/lib",
        "/lib64",
    }
    if p and Path(p).exists()
)
_JOB_PREFIX = str(JOB_DIR)

_BLOCKED_EVENTS = {
    "subprocess.Popen",
    "os.system",
    "os.posix_spawn",
    "os.posix_spawnp",
    "os.exec",
    "os.fork",
    "os.forkpty",
    "os.kill",
    "ctypes.dlopen",
    "ctypes.dlsym",
    "socket.__new__",
    "socket.connect",
    "socket.bind",
    "socket.getaddrinfo",
    "socket.sendmsg",
    "socket.sendto",
    "urllib.Request",
    "webbrowser.open",
}

_FS_READ_EVENTS = {
    "os.listdir",
    "os.scandir",
    "os.stat",
    "os.lstat",
    "os.access",
    "os.readlink",
    "os.chdir",
    "glob.glob",
}

_FS_WRITE_EVENTS = {
    "os.remove",
    "os.unlink",
    "os.rmdir",
    "os.mkdir",
    "os.rename",
    "os.replace",
    "os.chmod",
    "os.chown",
    "os.truncate",
    "os.symlink",
    "os.link",
    "shutil.copyfile",
    "shutil.rmtree",
}


def _resolve_candidate(raw_path) -> str | None:
    if isinstance(raw_path, int):
        return None
    if isinstance(raw_path, bytes):
        raw_path = raw_path.decode("utf-8", "replace")
    try:
        return str(Path(os.fspath(raw_path)).resolve())
    except Exception:
        return str(raw_path)


def _in_prefix(path_str: str, prefix: str) -> bool:
    return path_str == prefix or path_str.startswith(prefix + os.sep)


def _audit_hook(event: str, args: tuple) -> None:
    if event in _BLOCKED_EVENTS:
        raise PermissionError(f"沙箱安全限制：禁止执行敏感操作 ({event})")
    if event == "open" and args:
        path_str = _resolve_candidate(args[0])
        if path_str is None:
            return
        mode = str(args[1]) if len(args) > 1 and args[1] is not None else "r"
        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
        is_write = any(ch in mode for ch in ("w", "a", "x", "+")) or bool(
            flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        )
        if _in_prefix(path_str, _JOB_PREFIX):
            return
        if not is_write and any(_in_prefix(path_str, p) for p in _RO_PREFIXES):
            return
        raise PermissionError(f"沙箱安全限制：禁止访问外部文件系统路径 ({path_str})")
    if event in _FS_READ_EVENTS and args:
        path_str = _resolve_candidate(args[0])
        if path_str is None:
            return
        if _in_prefix(path_str, _JOB_PREFIX) or any(_in_prefix(path_str, p) for p in _RO_PREFIXES):
            return
        raise PermissionError(f"沙箱安全限制：禁止探测外部目录 ({path_str})")
    if event in _FS_WRITE_EVENTS and args:
        for arg in args[:2]:
            path_str = _resolve_candidate(arg)
            if path_str is not None and not _in_prefix(path_str, _JOB_PREFIX):
                raise PermissionError(f"沙箱安全限制：禁止修改外部文件系统 ({path_str})")


sys.addaudithook(_audit_hook)

stdout_buf = io.StringIO()
namespace = {
    "__builtins__": __builtins__,
    "__name__": "__main__",
    "raws": raws,
    "sources": sources,
    "output": None,
}

try:
    with redirect_stdout(stdout_buf):
        exec(compile(user_code, "<transform_script>", "exec"), namespace)
    out_val = namespace.get("output")
    if not isinstance(out_val, dict):
        raise ValueError("脚本必须将结果赋值给 dict 变量 `output`（至少包含 title 与 markdown）")
    res = {"ok": True, "output": out_val, "stdout": stdout_buf.getvalue()[:4000], "stderr": "", "error": None}
except BaseException:
    tb = traceback.format_exc()
    res = {"ok": False, "output": None, "stdout": stdout_buf.getvalue()[:4000], "stderr": tb[-4000:], "error": tb[-3000:]}

OUTPUT_PATH.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
'''


def _validate_output(out: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(out, dict):
        return None, "转换结果 output 必须是 JSON 对象"
    markdown = out.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        return None, "转换结果 output.markdown 必须是非空字符串"
    title = out.get("title")
    if not isinstance(title, str) or not title.strip():
        title = "未命名文档"
    snapshot_html = out.get("snapshot_html")
    if snapshot_html is not None and not isinstance(snapshot_html, str):
        snapshot_html = None
    next_url = out.get("next_url")
    if next_url is not None and not isinstance(next_url, str):
        next_url = None
    pagination = out.get("pagination")
    if isinstance(pagination, list):
        pagination = [str(x).strip() for x in pagination if isinstance(x, str) and x.strip()]
    else:
        pagination = []
    if next_url and next_url not in pagination:
        pagination.insert(0, next_url)
    return {
        "title": title.strip()[:120],
        "markdown": markdown.strip(),
        "snapshot_html": snapshot_html,
        "next_url": next_url,
        "pagination": pagination[:30],
    }, None


async def run_local_transform(
    raws: dict[str, dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    code: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> TransformResult:
    """在独立受限子进程（PEP 578 审计钩子 + 临时目录 + 超时强杀 + 内存限额）中执行转换脚本。"""
    timeout = max(1.0, min(MAX_TIMEOUT_SECONDS, float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS)))
    if not (code or "").strip():
        return TransformResult(ok=False, error="转换代码不能为空")

    with tempfile.TemporaryDirectory(prefix="kc_xform_") as tmp:
        job_dir = Path(tmp)
        harness = job_dir / "_harness.py"
        input_file = job_dir / "input.json"
        output_file = job_dir / "output.json"

        harness.write_text(_HARNESS_SCRIPT, encoding="utf-8")
        input_file.write_text(
            json.dumps(
                {"raws": raws, "sources": sources, "code": code, "timeout_seconds": timeout},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        clean_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "TMPDIR": str(job_dir),
        }

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(harness),
            str(job_dir),
            cwd=str(job_dir),
            env=clean_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            raw_out, raw_err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:  # noqa: BLE001
                pass
            return TransformResult(ok=False, error=f"转换脚本执行超时（>{timeout:.1f} 秒），已强行终止")

        if output_file.is_file():
            try:
                data = json.loads(output_file.read_text(encoding="utf-8"))
            except ValueError as exc:
                return TransformResult(ok=False, error=f"解析转换输出失败：{exc}")
            if not data.get("ok"):
                return TransformResult(
                    ok=False,
                    stdout=str(data.get("stdout") or "")[:MAX_OUTPUT_CHARS],
                    stderr=str(data.get("stderr") or "")[:MAX_OUTPUT_CHARS],
                    error=str(data.get("error") or "脚本执行失败")[:MAX_OUTPUT_CHARS],
                )
            validated, err = _validate_output(data.get("output"))
            if err:
                return TransformResult(
                    ok=False,
                    stdout=str(data.get("stdout") or "")[:MAX_OUTPUT_CHARS],
                    error=err,
                )
            return TransformResult(
                ok=True,
                output=validated,
                stdout=str(data.get("stdout") or "")[:MAX_OUTPUT_CHARS],
            )

        stderr_text = raw_err.decode("utf-8", "replace")[:MAX_OUTPUT_CHARS]
        stdout_text = raw_out.decode("utf-8", "replace")[:MAX_OUTPUT_CHARS]
        return TransformResult(
            ok=False,
            stdout=stdout_text,
            stderr=stderr_text,
            error=stderr_text or f"转换子进程异常退出（code={proc.returncode}）",
        )


async def execute_transform(
    raws: dict[str, dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    code: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    runner_url: str | None = None,
) -> TransformResult:
    """执行转换脚本：若配置了无卷断网 sidecar（KC_TRANSFORM_RUNNER_URL）则远程调用，否则走本地受限子进程。"""
    target_url = (runner_url if runner_url is not None else os.environ.get("KC_TRANSFORM_RUNNER_URL", "")).strip()
    if not target_url:
        return await run_local_transform(raws, sources, code, timeout_seconds=timeout_seconds)

    timeout = max(1.0, min(MAX_TIMEOUT_SECONDS, float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS)))
    endpoint = target_url.rstrip("/") + "/run"
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=timeout + 5.0) as client:
            resp = await client.post(
                endpoint,
                json={"raws": raws, "sources": sources, "code": code, "timeout_seconds": timeout},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return TransformResult(ok=False, error=f"调用隔离转换沙箱（{endpoint}）失败：{exc}")

    return TransformResult(
        ok=bool(data.get("ok")),
        output=data.get("output"),
        stdout=str(data.get("stdout") or "")[:MAX_OUTPUT_CHARS],
        stderr=str(data.get("stderr") or "")[:MAX_OUTPUT_CHARS],
        error=data.get("error"),
    )


# ---------- Sidecar HTTP 服务入口 ----------
class _RunRequest(BaseModel):
    raws: dict[str, dict[str, Any]] = Field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    code: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS


def create_runner_app() -> FastAPI:
    app = FastAPI(title="knowledge_collect_transform_runner")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/run")
    async def run_endpoint(req: _RunRequest):
        res = await run_local_transform(req.raws, req.sources, req.code, timeout_seconds=req.timeout_seconds)
        return {
            "ok": res.ok,
            "output": res.output,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "error": res.error,
        }

    return app


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("KC_RUNNER_PORT", "8601"))
    uvicorn.run(create_runner_app(), host="0.0.0.0", port=port, log_level="info")
