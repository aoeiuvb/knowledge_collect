#!/usr/bin/env bash
# 一键初始化：后端虚拟环境 + 依赖 + Camoufox 浏览器内核 + 前端依赖
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> 后端依赖"
cd "$ROOT/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
[ -f config.yaml ] || { cp config.example.yaml config.yaml; chmod 600 config.yaml; echo "已生成 backend/config.yaml，请填写 LLM api_key"; }

echo "==> Camoufox 浏览器内核（首次约 700MB，走系统代理下载）"
.venv/bin/python -m camoufox fetch

echo "==> 前端依赖"
cd "$ROOT/frontend"
pnpm install

echo "完成。开发模式：scripts/dev.sh；生产模式：scripts/start.sh"
