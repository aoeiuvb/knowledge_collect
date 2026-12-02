# ---- Stage 1: 构建前端静态产物 ----
FROM node:20-bookworm-slim AS frontend-builder

ARG NPM_REGISTRY=""
ARG PNPM_VERSION="10.26.2"

WORKDIR /src/frontend

RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm install -g "pnpm@${PNPM_VERSION}" \
    && if [ -n "$NPM_REGISTRY" ]; then pnpm config set registry "$NPM_REGISTRY"; fi

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY frontend/ ./
RUN pnpm build


# ---- Stage 2: Python 后端 + Camoufox 运行环境 + 静态托管 ----
FROM python:3.12-slim-bookworm AS runtime

ARG PIP_INDEX_URL=""
ARG PREFETCH_CAMOUFOX="false"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    XDG_CACHE_HOME=/cache \
    TZ=Asia/Shanghai \
    KC_PORT=8600 \
    DEBIAN_FRONTEND=noninteractive

WORKDIR /app/backend

# 基础工具与中文字体（保证网页渲染与 Git 自动提交正常）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        curl \
        ca-certificates \
        tzdata \
        fonts-noto-cjk \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# 安装后端 Python 依赖与 Camoufox (Firefox) 系统动态库
COPY backend/requirements.txt ./requirements.txt
RUN pip install --upgrade pip \
    && if [ -n "$PIP_INDEX_URL" ]; then \
         pip install -i "$PIP_INDEX_URL" -r requirements.txt; \
       else \
         pip install -r requirements.txt; \
       fi \
    && python -m playwright install-deps firefox \
    && rm -rf /var/lib/apt/lists/*

# 预置 fpgen 固定指纹模型（约 1.6MB，存于 site-packages/fpgen/data，避免运行时直连 GitHub 下载）；
# 可选：打离线自包含镜像时通过 --build-arg PREFETCH_CAMOUFOX=true 预下载浏览器内核
RUN mkdir -p /cache/camoufox /app/backend/data \
    && python -c "from camoufox.fpgen_model import ensure_fpgen_model; ensure_fpgen_model()" \
    && if [ "$PREFETCH_CAMOUFOX" = "true" ]; then python -m camoufox fetch; fi

# 拷贝后端代码、前端构建产物、容器入口脚本
COPY backend/ /app/backend/
COPY --from=frontend-builder /src/frontend/dist /app/frontend/dist
COPY docker/entrypoint.sh docker/loopback_bridge.py /app/docker/
RUN chmod +x /app/docker/entrypoint.sh /app/docker/loopback_bridge.py

EXPOSE 8600

ENTRYPOINT ["/app/docker/entrypoint.sh"]
