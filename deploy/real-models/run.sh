#!/usr/bin/env sh
set -eu

root_dir=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root_dir"

if [ "${RUN_RAG_REAL_MODEL_TESTS:-}" != "1" ]; then
  printf '%s\n' "拒绝执行：必须由 make rag-real-models 显式设置 RUN_RAG_REAL_MODEL_TESTS=1。" >&2
  exit 2
fi

env_file=${ENV_FILE:-deploy/.env.local}
real_models_overlay=deploy/env/real-models.env
runtime_env=deploy/.runtime/real-models.env
if [ ! -f "$env_file" ]; then
  printf '%s\n' "缺少 $env_file，请先执行 make init-env。" >&2
  exit 1
fi

python3 deploy/scripts/validate-request-budget.py "$env_file" "$real_models_overlay"

# 不直接 source .env.local：其中的扁平 RAG_* 变量是 Compose 插值名，不是 Python
# Settings 的嵌套变量。先复用统一同步器生成只含运行时变量的派生文件。
deploy/scripts/sync-env.sh "$env_file" "$runtime_env" >/dev/null

# 真实模型配置预检只继承派生的嵌套 RAG 配置，避免环境中的 Compose 插值名进入
# Pydantic 配置树；预检失败时尚未创建容器或发出模型请求。
env -i \
  "PATH=$PATH" \
  "UV_CACHE_DIR=${UV_CACHE_DIR:-/tmp/uv-cache}" \
  HAYSTACK_TELEMETRY_ENABLED=false \
  sh -c 'set -a; . "$1"; set +a; cd "$2"; exec uv run python -m knowsphere_rag.real_models_preflight' \
  sh "$runtime_env" "$root_dir/knowsphere-rag"

# 仅把派生的 RAG internal key 交给外部 HTTP 验收脚本；Compose 始终从两个 env
# 文件读取其配置与凭据，overlay 只覆盖隔离数据库、端口和 Worker 参数。
set -a
. "$runtime_env"
set +a

compose() {
  docker compose \
    --project-name knowsphere-real-models \
    --env-file "$env_file" \
    --env-file "$real_models_overlay" \
    -f deploy/compose.real-models.yaml "$@"
}

cleanup() {
  exit_code=$?
  if [ "$exit_code" -ne 0 ]; then
    compose logs --no-color --tail=200 api rag-api rag-worker || true
  fi
  # 普通检查仅删除容器和网络；显式重置才会删除 T10 隔离卷。
  compose down || true
  exit "$exit_code"
}
trap cleanup EXIT HUP INT TERM

compose up -d --build --wait
export REAL_MODELS_API_URL="http://127.0.0.1:${REAL_MODELS_API_PORT:-18082}"
export REAL_MODELS_RAG_URL="http://127.0.0.1:${REAL_MODELS_RAG_PORT:-18102}"
python3 tests/real_models/product_closure.py
