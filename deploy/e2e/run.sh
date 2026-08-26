#!/usr/bin/env sh
set -eu

root_dir=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root_dir"

env_file=${ENV_FILE:-deploy/.env.local}
e2e_overlay=deploy/env/e2e.env
if [ ! -f "$env_file" ]; then
  printf '%s\n' "缺少 $env_file，请先执行 make init-env。" >&2
  exit 1
fi

python3 deploy/scripts/validate-request-budget.py "$env_file" "$e2e_overlay"

# Compose 只从本机唯一凭据源读取密码和 API Key；E2E overlay 仅覆盖隔离
# 数据库、端口、重试和租约参数，不会触碰开发项目或开发数据卷。
set -a
. "$env_file"
. "$e2e_overlay"
set +a

compose() {
  docker compose \
    --project-name knowsphere-e2e \
    --env-file "$env_file" \
    --env-file "$e2e_overlay" \
    -f deploy/compose.e2e.yaml "$@"
}

cleanup() {
  exit_code=$?
  if [ "$exit_code" -ne 0 ]; then
    compose logs --no-color --tail=200 api rag-api rag-worker mock-models rag-proxy || true
  fi
  # 日常验收只移除容器和网络，保留 E2E 数据卷；显式清空使用 make e2e-reset。
  compose down || true
  exit "$exit_code"
}
trap cleanup EXIT HUP INT TERM

compose up -d --build --wait
export E2E_API_URL="http://127.0.0.1:${E2E_API_PORT:-18081}"
export E2E_RAG_URL="http://127.0.0.1:${E2E_RAG_PORT:-18101}"
export E2E_MOCK_URL="http://127.0.0.1:${E2E_MOCK_PORT:-19090}"
export E2E_PROXY_URL="http://127.0.0.1:${E2E_RAG_PROXY_PORT:-19091}"
export E2E_COMPOSE_PROJECT=knowsphere-e2e
export E2E_COMPOSE_FILE=deploy/compose.e2e.yaml
export E2E_COMPOSE_ENV_FILES="$env_file,$e2e_overlay"
python3 tests/e2e/test_cross_service.py
