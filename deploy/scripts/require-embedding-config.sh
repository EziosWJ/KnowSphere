#!/usr/bin/env sh
set -eu

source_file=${1:-deploy/.env.local}

if [ ! -f "$source_file" ]; then
  printf '%s\n' "缺少 $source_file，请先执行 make init-env。" >&2
  exit 1
fi

missing=0
for name in RAG_EMBEDDING_BASE_URL RAG_EMBEDDING_MODEL RAG_EMBEDDING_API_KEY; do
  value=$(sed -n "s/^$name=//p" "$source_file" | tail -n 1)
  if [ -z "$value" ]; then
    printf '%s\n' "缺少 $name，RAG Worker 不会使用隐式 Mock 启动。" >&2
    missing=1
  fi
done

[ "$missing" -eq 0 ]
