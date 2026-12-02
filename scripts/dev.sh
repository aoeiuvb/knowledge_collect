#!/usr/bin/env bash
# 开发模式：后端热重载(8600) + 前端 Vite(5173)，Ctrl+C 同时退出
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT INT TERM

(cd "$ROOT/backend" && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8600 --reload --reload-dir app --timeout-graceful-shutdown 3) &
(cd "$ROOT/frontend" && pnpm dev) &

echo "前端：http://127.0.0.1:5173   后端：http://127.0.0.1:8600/docs"
wait
