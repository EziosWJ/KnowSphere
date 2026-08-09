# knowsphere-rag

知域的独立 Python RAG 执行服务。服务运行配置不写入 `rag.rag_profile`；后者是知识库引用的持久化策略版本。

## 本地运行

前置条件：Python 3.12、uv，以及由根目录 `make dev-deps` 启动的本地 PostgreSQL + pgvector。项目开发库位于 `127.0.0.1:5432`，数据库名和用户名均为 `base_go_api`。

```zsh
make dev-deps
make migrate
make rag
```

`/health` 只确认进程存活；`/ready` 额外检查 PostgreSQL、`vector` 扩展以及已配置模型服务的 `health_url`。迁移必须显式运行，API 不会自动创建或升级数据库 Schema。

## Compose 运行

本地跨服务 Compose 只由仓库根目录管理。执行 `make stack` 会以容器网络中的 `postgres:5432` 依次运行 RAG migration 与 API，并在 `http://127.0.0.1:18100/ready` 可用后返回；详情见 [deploy/README.md](../deploy/README.md)。

## 配置优先级

```text
代码默认值 → configs/config.yaml → configs/config.{APP_ENV}.yaml → RAG_* 环境变量 / Secret
```

嵌套环境变量使用双下划线，例如 `RAG_DATABASE__PASSWORD`、`RAG_MODELS__EMBEDDING__HEALTH_URL`。`RAG_INTERNAL_API_KEY` 是 `security.internal_api_key` 的简写。真实凭据不得提交。

## 文档索引

`POST /v1/knowledge-bases/{knowledge_base_id}/documents` 接受 `multipart/form-data` 的 `file` 与可选 JSON 字段 `metadata`。支持 PDF、DOCX、TXT、Markdown；服务计算 SHA-256，使用 `Idempotency-Key` 处理重试，并先创建 `rag.index_job`，不在 API 请求中同步索引。

`POST /v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}/reindex` 会为同一文档创建新索引版本；旧活动版本在新版本成功前继续可用。`DELETE` 同路径会在一个数据库事务中删除文档、分块与向量，提交后尽力清理本地副本。

Worker 为独立的单进程轮询器，默认不随 Compose 启动，避免在未配置 Embedding 服务时产生失败任务。完成 Embedding 配置后启动：

在 `deploy/.env.local` 填写 `RAG_EMBEDDING_BASE_URL`、`RAG_EMBEDDING_MODEL` 和 `RAG_EMBEDDING_API_KEY` 后执行 `make rag-worker`。任一项缺失时命令会失败，绝不使用隐式 Mock 启动。

API 与 Worker 共享 `knowsphere_rag_documents` 卷；索引任务、文档副本与向量均不进入 Go 的 Schema。

## 验证

```zsh
uv run pytest
make rag-integration
```

第二条命令只连接 `127.0.0.1:15432/knowsphere_test` 的隔离 pgvector 数据库，并在测试前显式执行 RAG migration；测试代码拒绝任何开发库连接。
