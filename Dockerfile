# nnnu 单容器镜像（§13）：frontend-build（Next standalone）→ backend（Python 包）→ runtime 合并。
# 运行拓扑：单容器里 Next 监听 3782 对外，Page 代理 /api/* 与 /ws/* 到同容器 127.0.0.1:8001 的后端。
# 构建参数：--build-arg NNNU_EXTRAS=rag 可按需装可选重依赖（默认只装核心依赖）。

ARG PYTHON_VERSION=3.12

# ---------- 1) 前端构建：Next standalone ----------
FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
ENV NEXT_TELEMETRY_DISABLED=1
# 不在构建期注入 NNNU_API_BASE_URL：web/proxy.ts 默认 http://127.0.0.1:8001 正好是容器内后端端口
RUN npm run build

# ---------- 2) 后端依赖与包 ----------
FROM python:${PYTHON_VERSION}-slim-bookworm AS backend
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
ARG NNNU_EXTRAS=""
COPY pyproject.toml ./
COPY src ./src
RUN if [ -n "$NNNU_EXTRAS" ]; then pip install ".[${NNNU_EXTRAS}]"; else pip install .; fi

# ---------- 3) 运行时：Python + Node 同容器 ----------
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    NODE_ENV=production \
    NNNU_HOME=/app \
    NNNU_HOST=127.0.0.1 \
    NNNU_BACKEND_PORT=8001 \
    NNNU_API_BASE_URL=http://127.0.0.1:8001
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 ca-certificates passwd \
    && rm -rf /var/lib/apt/lists/*
# 官方 node 可执行文件（Next standalone 只需要 node，不需要 npm）
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
# 后端 Python 包（含第三方依赖）
COPY --from=backend /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
# 前端 standalone 产物 + 静态文件
COPY --from=frontend-build /app/web/.next/standalone /app/web
COPY --from=frontend-build /app/web/.next/static /app/web/.next/static
COPY --from=frontend-build /app/web/public /app/web/public
# 非包内的运行时资源（提示词 / 内置目录）与许可证
COPY prompts /app/prompts
COPY catalogs /app/catalogs
COPY LICENSE NOTICE.md /app/
COPY docker-entrypoint.sh /usr/local/bin/nnnu-entrypoint
RUN chmod +x /usr/local/bin/nnnu-entrypoint \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin nnnu \
    && mkdir -p /app/data \
    && chown -R nnnu:nnnu /app

USER nnnu
WORKDIR /app
VOLUME ["/app/data"]
EXPOSE 3782
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3782/api/v1/health', timeout=3)"
ENTRYPOINT ["nnnu-entrypoint"]
