#!/usr/bin/env bash
# 生产模式：构建前端后由后端单进程托管（http://127.0.0.1:8600）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

cd "$ROOT/frontend" && pnpm build
cd "$ROOT/backend"
HOST=$(.venv/bin/python -c "from app.core.config import load_config as l; print(l().server.host)")
PORT=$(.venv/bin/python -c "from app.core.config import load_config as l; print(l().server.port)")
echo "访问：http://$HOST:$PORT"
exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
