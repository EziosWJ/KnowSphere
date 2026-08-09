#!/usr/bin/env sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
template="$script_dir/../.env.example"
target=${1:-"$script_dir/../.env.local"}

if [ -e "$target" ]; then
  printf '%s\n' "已保留现有 $target（不会覆盖）。"
  exit 0
fi

if ! command -v openssl >/dev/null 2>&1; then
  printf '%s\n' "缺少 openssl，无法安全生成本机开发密钥。" >&2
  exit 1
fi

target_dir=$(dirname -- "$target")
mkdir -p "$target_dir"
umask 077
jwt_secret=$(openssl rand -hex 32)
rag_api_key=$(openssl rand -hex 32)
temporary_file=$(mktemp "$target_dir/.env.local.XXXXXX")
trap 'rm -f "$temporary_file"' EXIT HUP INT TERM

awk -v jwt_secret="$jwt_secret" -v rag_api_key="$rag_api_key" '
  $0 == "APP_JWT__SECRET=" { print "APP_JWT__SECRET=" jwt_secret; next }
  $0 == "RAG_INTERNAL_API_KEY=" { print "RAG_INTERNAL_API_KEY=" rag_api_key; next }
  { print }
' "$template" > "$temporary_file"
mv "$temporary_file" "$target"
trap - EXIT HUP INT TERM
printf '%s\n' "已创建 $target；请替换 POSTGRES_PASSWORD 并按需填写模型配置。"
