#!/usr/bin/env bash
# nnnu 容器入口：同容器拉起后端（127.0.0.1:8001）与 Next standalone（0.0.0.0:3782）。
# 任一进程退出就停掉另一个，让编排器（Docker restart policy / compose）统一拉起。
set -euo pipefail

export NNNU_HOME="${NNNU_HOME:-/app}"
export NNNU_HOST="${NNNU_HOST:-127.0.0.1}"
export NNNU_BACKEND_PORT="${NNNU_BACKEND_PORT:-8001}"
export NNNU_API_BASE_URL="${NNNU_API_BASE_URL:-http://127.0.0.1:8001}"
FRONTEND_PORT="${NNNU_FRONTEND_PORT:-3782}"

mkdir -p "$NNNU_HOME/data"

python -m nnnu.api.run_server &
backend_pid=$!

(
  cd /app/web
  HOSTNAME=0.0.0.0 PORT="$FRONTEND_PORT" NODE_ENV=production exec node server.js
) &
frontend_pid=$!

shutdown() {
  kill -TERM "$backend_pid" "$frontend_pid" 2>/dev/null || true
}
trap shutdown TERM INT

# 等任意一端先退出，然后收掉另一端并退出（容器整体停止）
wait -n "$backend_pid" "$frontend_pid" || true
shutdown
wait || true
