ENV_FILE ?= deploy/.env.local
DEPLOY_DIR := deploy
DEV_POSTGRES_VOLUME := base_go_api_postgres_data
DEV_COMPOSE := docker compose --project-name knowsphere-dev --env-file $(ENV_FILE) -f $(DEPLOY_DIR)/compose.yaml
TEST_ENV_FILE := deploy/env/test.env
TEST_COMPOSE := docker compose --project-name knowsphere-test --env-file $(ENV_FILE) --env-file $(TEST_ENV_FILE) -f $(DEPLOY_DIR)/compose.test.yaml

.DEFAULT_GOAL := help

.PHONY: help init-env sync-env sync-test-env dev-deps dev-down migrate stack logs api rag web rag-worker rag-real-models rag-real-models-reset test-db test-db-down test-db-reset rag-integration contracts e2e e2e-reset verify

help: ## 显示本地开发命令
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "%-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

init-env: ## 首次创建 deploy/.env.local（绝不覆盖已有文件）
	@$(DEPLOY_DIR)/scripts/init-env.sh "$(ENV_FILE)"

sync-env: ## 从唯一环境来源生成原生运行派生环境
	@$(DEPLOY_DIR)/scripts/sync-env.sh "$(ENV_FILE)" "$(DEPLOY_DIR)/.runtime/native.env"

sync-test-env: ## 生成隔离 RAG 集成测试的派生环境
	@$(DEPLOY_DIR)/scripts/sync-env.sh "$(ENV_FILE)" "$(DEPLOY_DIR)/.runtime/test.env" "$(TEST_ENV_FILE)"

dev-deps: ## 启动 PostgreSQL + pgvector 并等待健康检查
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@docker volume create $(DEV_POSTGRES_VOLUME) >/dev/null
	@$(DEV_COMPOSE) up -d --wait postgres

dev-down: ## 停止开发依赖（保留数据卷）
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(DEV_COMPOSE) down

migrate: dev-deps ## 显式执行 Go 与 RAG migration
	@$(DEV_COMPOSE) run --build --rm go-migrate
	@$(DEV_COMPOSE) run --build --rm rag-migrate

stack: dev-deps ## 后台启动已迁移的 Go/RAG 验收栈并等待健康
	@python3 $(DEPLOY_DIR)/scripts/validate-request-budget.py "$(ENV_FILE)"
	@$(DEV_COMPOSE) up -d --build --wait api rag-api

logs: ## 查看服务日志；可选 SERVICE=api 或 rag-api
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(DEV_COMPOSE) logs -f $(SERVICE)

api: sync-env ## 原生启动 Go API（支持 IDE 外快速调试）
	@set -a; . "$(DEPLOY_DIR)/.runtime/native.env"; set +a; cd base-go-api && go run ./cmd/api

rag: sync-env ## 原生启动 RAG API（自动重载）
	@set -a; . "$(DEPLOY_DIR)/.runtime/native.env"; set +a; cd knowsphere-rag && uv run python -m knowsphere_rag

web: sync-env ## 原生启动前端，并将 /api 代理至 Go API
	@set -a; . "$(DEPLOY_DIR)/.runtime/native.env"; set +a; cd react-admin && npm run dev -- --port "$$WEB_PORT"

rag-worker: ## 启动真实 Embedding 配置下的 RAG Worker
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(DEPLOY_DIR)/scripts/require-embedding-config.sh "$(ENV_FILE)"
	@$(DEV_COMPOSE) --profile indexing up -d --build --wait rag-worker

rag-real-models: ## 显式运行隔离的真实 Embedding/Reranker/Chat 产品闭环
	@RUN_RAG_REAL_MODEL_TESTS=1 ENV_FILE="$(ENV_FILE)" sh $(DEPLOY_DIR)/real-models/run.sh

rag-real-models-reset: ## 显式清空 T10 真实模型验收的隔离容器、数据卷和网络
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@docker compose --project-name knowsphere-real-models --env-file $(ENV_FILE) --env-file deploy/env/real-models.env -f $(DEPLOY_DIR)/compose.real-models.yaml down --volumes

# 测试数据库与集成测试命令由 Issue #14 在此处维护；不得复用开发库或数据卷。
test-db: ## 启动隔离 pgvector 测试库（15432）
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(TEST_COMPOSE) up -d --wait postgres

test-db-down: ## 停止隔离测试库（保留测试数据卷）
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(TEST_COMPOSE) down

test-db-reset: ## 显式删除并重建隔离测试库；绝不影响开发库
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(TEST_COMPOSE) down --volumes
	@$(TEST_COMPOSE) up -d --wait postgres

rag-integration: test-db sync-test-env ## 显式迁移并运行隔离 RAG pgvector 集成测试
	@set -a; . "$(DEPLOY_DIR)/.runtime/test.env"; set +a; cd knowsphere-rag && HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR="$${UV_CACHE_DIR:-/tmp/uv-cache}" uv run alembic upgrade head && HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR="$${UV_CACHE_DIR:-/tmp/uv-cache}" uv run pytest tests/integration

contracts: ## 校验 RAG OpenAPI、Go 产品 Swagger 与前端能力边界是否漂移
	@PYTHONDONTWRITEBYTECODE=1 python3 deploy/scripts/test_validate_request_budget.py
	@cd knowsphere-rag && HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR="$${UV_CACHE_DIR:-/tmp/uv-cache}" uv run pytest tests/unit/test_openapi_contract.py tests/unit/test_capabilities_api.py tests/unit/test_knowledge_bases_api.py tests/unit/test_document_status_api.py tests/unit/test_chat.py tests/unit/test_config.py
	@cd base-go-api && GOCACHE="$${GOCACHE:-/tmp/knowsphere-go-cache}" go test ./internal/app ./internal/ragclient ./internal/capability ./internal/knowledgebase ./internal/knowledgedocument
	@cd react-admin && npm run contracts:check

e2e: ## 运行真实 HTTP + Mock 模型的隔离跨服务验收
	@$(DEPLOY_DIR)/e2e/run.sh

e2e-reset: ## 显式清空 T9 E2E 容器、数据卷和网络（绝不影响开发/普通测试卷）
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@docker compose --project-name knowsphere-e2e --env-file $(ENV_FILE) --env-file deploy/env/e2e.env -f $(DEPLOY_DIR)/compose.e2e.yaml down --volumes

verify: ## 验证 Compose、Go、RAG、契约与跨服务 Mock E2E（不要求真实模型服务）
	@test -f "$(ENV_FILE)" || { echo "缺少 $(ENV_FILE)，请先执行 make init-env"; exit 1; }
	@$(DEV_COMPOSE) config --quiet
	@$(TEST_COMPOSE) config --quiet
	@docker compose --project-name knowsphere-e2e --env-file $(ENV_FILE) --env-file deploy/env/e2e.env -f $(DEPLOY_DIR)/compose.e2e.yaml config --quiet
	@$(MAKE) contracts
	@cd base-go-api && go test ./... && go test -tags=integration ./integration && go vet ./...
	@cd knowsphere-rag && HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR="$${UV_CACHE_DIR:-/tmp/uv-cache}" uv run pytest tests/unit
	@cd react-admin && npm test && npm run lint && npm run build
	@$(MAKE) rag-integration
	@$(MAKE) e2e
