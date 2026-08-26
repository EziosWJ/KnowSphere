#!/usr/bin/env sh
set -eu

source_file=${1:-deploy/.env.local}
target_file=${2:-deploy/.runtime/native.env}
overlay_file=${3:-}

if [ ! -f "$source_file" ]; then
  printf '%s\n' "缺少 $source_file，请先执行 make init-env。" >&2
  exit 1
fi

# 原生运行直接消费唯一环境源，启动前必须验证 Go/RAG 请求预算接线。
# 隔离测试 overlay 只生成测试派生环境，E2E/真实模型入口会在 Compose 启动前
# 对合并后的环境显式校验，避免在这里重复读取或改写 overlay。
if [ -z "$overlay_file" ]; then
  script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
  python3 "$script_dir/validate-request-budget.py" "$source_file"
fi

read_value() {
  if [ -n "$overlay_file" ] && [ -f "$overlay_file" ]; then
    overlay_value=$(sed -n "s/^$1=//p" "$overlay_file" | tail -n 1)
    if [ -n "$overlay_value" ]; then
      printf '%s\n' "$overlay_value"
      return
    fi
  fi
  sed -n "s/^$1=//p" "$source_file" | tail -n 1
}

postgres_db=$(read_value POSTGRES_DB)
postgres_user=$(read_value POSTGRES_USER)
postgres_password=$(read_value POSTGRES_PASSWORD)
jwt_secret=$(read_value APP_JWT__SECRET)
rag_api_key=$(read_value RAG_INTERNAL_API_KEY)
api_port=$(read_value API_PORT)
rag_port=$(read_value RAG_PORT)
web_port=$(read_value WEB_PORT)
postgres_host_port=$(read_value POSTGRES_HOST_PORT)
run_rag_integration_tests=$(read_value RUN_RAG_INTEGRATION_TESTS)

postgres_host_port=${postgres_host_port:-5432}

if [ -z "$postgres_db" ] || [ -z "$postgres_user" ] || [ -z "$postgres_password" ] || [ -z "$jwt_secret" ] || [ -z "$rag_api_key" ]; then
  printf '%s\n' "环境文件缺少 PostgreSQL、JWT 或 RAG API Key 所需值。" >&2
  exit 1
fi

target_dir=$(dirname -- "$target_file")
mkdir -p "$target_dir"
umask 077
temporary_file=$(mktemp "$target_dir/native.env.XXXXXX")
trap 'rm -f "$temporary_file"' EXIT HUP INT TERM

{
  printf '%s\n' '# 从 deploy/.env.local 自动生成；请勿直接编辑。'
  printf '%s\n' 'APP_ENV=dev'
  printf 'APP_DATABASE__URL=postgres://127.0.0.1:%s/%s?sslmode=disable\n' "$postgres_host_port" "$postgres_db"
  printf 'APP_DATABASE__USERNAME=%s\n' "$postgres_user"
  printf 'APP_DATABASE__PASSWORD=%s\n' "$postgres_password"
  printf 'APP_JWT__SECRET=%s\n' "$jwt_secret"
  printf 'APP_HTTP__ADDRESS=:%s\n' "$api_port"
  printf 'APP_RAG__BASE_URL=http://127.0.0.1:%s\n' "$rag_port"
  printf 'APP_RAG__API_KEY=%s\n' "$rag_api_key"
  for mapping in \
    RAG_REQUEST_TIMEOUT:APP_RAG__TIMEOUT \
    RAG_REQUEST_BUDGET:APP_RAG__REQUEST_BUDGET \
    RAG_RESPONSE_MARGIN:APP_RAG__RESPONSE_MARGIN \
    RAG_CLEANUP_MARGIN:APP_RAG__CLEANUP_MARGIN \
    RAG_RECONCILIATION_INTERVAL:APP_RAG__RECONCILIATION__INTERVAL \
    RAG_RECONCILIATION_BATCH_SIZE:APP_RAG__RECONCILIATION__BATCH_SIZE \
    RAG_RECONCILIATION_TIMEOUT:APP_RAG__RECONCILIATION__TIMEOUT \
    RAG_RECONCILIATION_BACKOFF:APP_RAG__RECONCILIATION__BACKOFF \
    RAG_RECONCILIATION_CONCURRENCY:APP_RAG__RECONCILIATION__CONCURRENCY; do
    source_name=${mapping%%:*}
    target_name=${mapping#*:}
    value=$(read_value "$source_name")
    [ -n "$value" ] && printf '%s=%s\n' "$target_name" "$value"
  done
  api_http_write_timeout=$(read_value API_HTTP_WRITE_TIMEOUT)
  [ -n "$api_http_write_timeout" ] && printf 'APP_HTTP__WRITE_TIMEOUT=%s\n' "$api_http_write_timeout"
  printf 'WEB_PORT=%s\n' "$web_port"
  printf 'VITE_API_PROXY_TARGET=http://127.0.0.1:%s\n' "$api_port"
  printf '%s\n' 'RAG_SERVICE__HOST=0.0.0.0'
  printf 'RAG_SERVICE__PORT=%s\n' "$rag_port"
  printf 'RAG_DATABASE__URL=postgresql://127.0.0.1:%s/%s?sslmode=disable\n' "$postgres_host_port" "$postgres_db"
  printf 'RAG_DATABASE__USERNAME=%s\n' "$postgres_user"
  printf 'RAG_DATABASE__PASSWORD=%s\n' "$postgres_password"
  query_timeout=$(read_value RAG_DATABASE_QUERY_TIMEOUT_SECONDS)
  [ -n "$query_timeout" ] && printf 'RAG_DATABASE__QUERY_TIMEOUT_SECONDS=%s\n' "$query_timeout"
  request_budget_seconds=$(read_value RAG_REQUEST_BUDGET_SECONDS)
  [ -n "$request_budget_seconds" ] && printf 'RAG_REQUEST__BUDGET_SECONDS=%s\n' "$request_budget_seconds"
  cleanup_margin_seconds=$(read_value RAG_REQUEST_CLEANUP_MARGIN_SECONDS)
  [ -n "$cleanup_margin_seconds" ] && printf 'RAG_REQUEST__CLEANUP_MARGIN_SECONDS=%s\n' "$cleanup_margin_seconds"
  printf 'RAG_INTERNAL_API_KEY=%s\n' "$rag_api_key"
  [ -n "$run_rag_integration_tests" ] && printf 'RUN_RAG_INTEGRATION_TESTS=%s\n' "$run_rag_integration_tests"
  for mapping in \
    RAG_EMBEDDING_BASE_URL:RAG_MODELS__EMBEDDING__BASE_URL \
    RAG_EMBEDDING_MODEL:RAG_MODELS__EMBEDDING__MODEL \
    RAG_EMBEDDING_API_KEY:RAG_MODELS__EMBEDDING__API_KEY \
    RAG_EMBEDDING_HEALTH_URL:RAG_MODELS__EMBEDDING__HEALTH_URL \
    RAG_RERANKER_BASE_URL:RAG_MODELS__RERANKER__BASE_URL \
    RAG_RERANKER_MODEL:RAG_MODELS__RERANKER__MODEL \
    RAG_RERANKER_API_KEY:RAG_MODELS__RERANKER__API_KEY \
    RAG_RERANKER_HEALTH_URL:RAG_MODELS__RERANKER__HEALTH_URL \
    RAG_MODEL_TIMEOUT_SECONDS:RAG_MODELS__TIMEOUT_SECONDS \
    RAG_MODEL_HEALTH_TIMEOUT_SECONDS:RAG_MODELS__HEALTH_TIMEOUT_SECONDS \
    RAG_CHAT_BASE_URL:RAG_MODELS__CHAT__BASE_URL \
    RAG_CHAT_MODEL:RAG_MODELS__CHAT__MODEL \
    RAG_CHAT_API_KEY:RAG_MODELS__CHAT__API_KEY \
    RAG_CHAT_HEALTH_URL:RAG_MODELS__CHAT__HEALTH_URL \
    RAG_WORKER_NAME:RAG_INDEXING__WORKER_NAME \
    RAG_WORKER_HEARTBEAT_TIMEOUT_SECONDS:RAG_INDEXING__WORKER_HEARTBEAT_TIMEOUT_SECONDS; do
    source_name=${mapping%%:*}
    target_name=${mapping#*:}
    value=$(read_value "$source_name")
    [ -n "$value" ] && printf '%s=%s\n' "$target_name" "$value"
  done
} > "$temporary_file"

mv "$temporary_file" "$target_file"
trap - EXIT HUP INT TERM
printf '%s\n' "已生成 $target_file。"
