#!/usr/bin/env bash
set -euo pipefail

KC_PORT="${KC_PORT:-8600}"
BRIDGE_PID=""
UVICORN_PID=""
READY_FILE="/tmp/kc_bridge.ready"

# 允许容器内 git 操作宿主机挂载的仓库目录，避免修改只读挂载的 ~/.gitconfig
if [ -z "${GIT_CONFIG_COUNT:-}" ]; then
  export GIT_CONFIG_COUNT=1
  export GIT_CONFIG_KEY_0="safe.directory"
  export GIT_CONFIG_VALUE_0="*"
fi

CAMOUFOX_DIR="${XDG_CACHE_HOME:-/cache}/camoufox"
[ -d "$CAMOUFOX_DIR" ] || mkdir -p "$CAMOUFOX_DIR"
mkdir -p "${KC_DATA_DIR:-/app/backend/data}"

cleanup() {
  if [ -n "$UVICORN_PID" ] && kill -0 "$UVICORN_PID" 2>/dev/null; then
    kill -TERM "$UVICORN_PID" 2>/dev/null || true
    wait "$UVICORN_PID" 2>/dev/null || true
  fi
  if [ -n "$BRIDGE_PID" ] && kill -0 "$BRIDGE_PID" 2>/dev/null; then
    kill -TERM "$BRIDGE_PID" 2>/dev/null || true
    wait "$BRIDGE_PID" 2>/dev/null || true
  fi
}

# 按需启动容器内 loopback 透明端口转发（如 7863=llm-gateway:7863,10808=192.0.2.10:10818）
if [ -n "${KC_PORT_FORWARDS:-}" ]; then
  rm -f "$READY_FILE"
  KC_BRIDGE_READY_FILE="$READY_FILE" python /app/docker/loopback_bridge.py &
  BRIDGE_PID=$!
  for _ in $(seq 1 50); do
    if [ -f "$READY_FILE" ]; then
      break
    fi
    if ! kill -0 "$BRIDGE_PID" 2>/dev/null; then
      echo "[entrypoint] loopback_bridge 异常退出" >&2
      wait "$BRIDGE_PID" || true
      exit 1
    fi
    sleep 0.1
  done
  trap cleanup EXIT INT TERM
fi

# 检查外挂卷中是否已有匹配版本的 Camoufox 浏览器内核；缺失时首次自动下载（若挂载为只读则给出明确提示）
if [ "${KC_SKIP_CAMOUFOX_FETCH:-0}" != "1" ]; then
  if ! python -c "import camoufox.pkgman as p; p.camoufox_path(download_if_missing=False)" >/dev/null 2>&1; then
    if [ -w "$CAMOUFOX_DIR" ]; then
      echo "[entrypoint] 未检测到匹配版本的 Camoufox 内核，正在下载到 $CAMOUFOX_DIR ..."
      if ! python -m camoufox fetch; then
        echo "[entrypoint] 警告：Camoufox 内核自动下载失败（服务仍将继续启动，HTTP 抓取不受影响；可配置代理后执行 'docker exec <容器> python -m camoufox fetch' 重试）" >&2
      fi
    else
      echo "[entrypoint] 警告：$CAMOUFOX_DIR 当前以只读挂载且未检测到匹配版本的 Camoufox 内核（如需下载请在 .env 中临时设置 KC_CAMOUFOX_MOUNT_MODE=rw 后重启）" >&2
    fi
  else
    echo "[entrypoint] Camoufox 内核已就绪（复用缓存）"
  fi
fi

UVICORN_ARGS=(
  uvicorn app.main:app
  --host 0.0.0.0
  --port "$KC_PORT"
  --timeout-graceful-shutdown 5
)

if [ -z "$BRIDGE_PID" ]; then
  exec "${UVICORN_ARGS[@]}"
fi

"${UVICORN_ARGS[@]}" &
UVICORN_PID=$!
set +e
wait "$UVICORN_PID"
EXIT_CODE=$?
set -e
UVICORN_PID=""
exit "$EXIT_CODE"
