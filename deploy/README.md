# 本地开发入口

`deploy/` 是本地跨服务编排的唯一入口。日常断点仍使用原生 Go、Python 和前端进程；Docker Compose 用于开发依赖和集成验收。

## 首次使用

```zsh
make init-env
# 编辑 deploy/.env.local，至少替换 POSTGRES_PASSWORD
make dev-deps
make sync-env
```

`make dev-deps` 只启动 PostgreSQL 17 + pgvector，监听 `${HOST_BIND_ADDRESS}:5432`，复用 `base_go_api_postgres_data`。它不执行 migration；请在需要变更 Schema 时显式执行 `make migrate`。

`deploy/.env.local` 是唯一可编辑的本机环境来源，且不会提交。`make sync-env` 把它转换为 `deploy/.runtime/native.env`，供原生运行和 IDE 调试使用；派生文件不可编辑。

## 常用命令

```zsh
make dev-deps                 # 后台启动并等待 PostgreSQL 健康
make logs SERVICE=postgres    # 订阅 PostgreSQL 日志
make dev-down                 # 停止依赖，不删除数据卷
make migrate                  # 显式执行 Go 与 RAG migration
make stack                    # 启动已迁移的 Go API :18080 和 RAG API :18100，并等待健康
make api                      # 原生启动 Go API：http://127.0.0.1:18080
make rag                      # 原生启动 RAG API：http://127.0.0.1:18100
make web                      # 原生启动前端：http://127.0.0.1:15173
make rag-worker               # 仅在真实 Embedding 配置完整时启动 Worker
make test-db                  # 启动隔离测试库：http://127.0.0.1:15432
make rag-integration          # 迁移并运行隔离 RAG pgvector 集成测试
make test-db-reset            # 显式清空并重建隔离测试库
make e2e                      # 启动独立 knowsphere-e2e 项目并运行真实 HTTP + Mock 闭环
make e2e-reset                # 显式清空 T9 E2E 数据卷
make rag-real-models          # 以真实 Embedding/Reranker/Chat 跑隔离产品闭环
make rag-real-models-reset    # 显式清空 T10 真实模型验收数据卷
make verify                   # Compose、Go/RAG 测试的统一验证
```

## 契约发布门禁

`make contracts` 是 Browser→Go→RAG 的机器契约门禁：它先校验提交的 RAG OpenAPI
与运行时快照，再运行能力、知识库普通编辑、知识文档生命周期、非流式试问的消费者
契约（含状态枚举、命令、幂等、结构化错误、request ID 和 deadline），并校验 Go
Swagger 生成快照与前端边界产物。`make e2e` 和 `make verify` 继续提供当前版本的
真实 HTTP + Mock 模型证据；它们不宣称真实模型或历史版本兼容。

跨服务演进遵循 **add → consume → remove**：先增加兼容字段或枚举值，等消费者完成
部署并消费后，再删除旧字段或语义。当前尚未开始独立发布，因此不伪造上一版本；当
Go 与 RAG 开始独立发布、需要滚动升级或跨版本回滚时，发布流程必须启用当前版本与
上一发布版本的兼容矩阵，并把矩阵结果加入 `make verify` 的发布证据。

`make api`、`make rag` 和 `make web` 均先生成并读取 `deploy/.runtime/native.env`。前端请求固定使用相对路径 `/api`，Vite 会代理到环境文件生成的 Go API 地址。VS Code 的 Go/RAG 启动配置也会在调试前同步同一份环境文件。

`make migrate` 是唯一执行 Go 与 RAG migration 的命令；应在首次初始化或拉取到新的 migration 后、启动服务前显式执行。`make stack` 只依赖健康的 `postgres` 并启动 API，绝不执行 migration。容器内数据库地址固定为 `postgres:5432`。Go API 的 `/ready` 与 RAG API 的 `/ready` 均通过后命令才返回。前端和 RAG Worker 不属于默认验收栈：前端保持原生热更新，Worker 需要真实 Embedding 配置。

测试数据库使用 `knowsphere-test` Compose 项目、`knowsphere_test_postgres_data` 卷和 `15432` 端口，绝不读取或重置开发数据库。`make test-db-reset` 是唯一清空该测试卷的命令；`make dev-down` 与 `make test-db-down` 均保留数据卷。

T9 跨服务验收使用独立的 `knowsphere-e2e` Compose 项目和以下端口：PostgreSQL `15433`、Go API `18081`、RAG API `18101`、Mock 模型 `19090`、故障代理 `19091`。数据卷为 `knowsphere_e2e_postgres_data`、`knowsphere_e2e_rag_documents` 和 `knowsphere_e2e_uploads`，与开发和普通测试卷完全分离。Mock 服务实现 OpenAI-compatible Embedding/Chat 与 `/v1/rerank`，健康响应明确带 `provider=mock`；普通开发栈不会启动它，也不要求真实模型配置。

`make e2e` 每次显式运行 Go/RAG migration，启动真实 HTTP 服务、RAG Worker 和隔离 pgvector，然后执行建库、幂等上传、索引、对账、试问、模型错误、RAG/租约恢复、联合试问和删除验收。普通运行会移除容器但保留 E2E 数据卷；只有 `make e2e-reset` 才会删除该 E2E 卷。失败时命令保留最后 200 行 Go、RAG、Worker、Mock 和故障代理日志，便于排障。

## 真实模型产品闭环（T10）

`make verify` 与 `make e2e` 只证明开发完成：它们使用明确标识的 Mock 模型，不会消耗真实模型资源，不能作为生产就绪结论。生产接入的最后证据必须由 `make rag-real-models` 取得；该命令没有 Mock、固定答案或进程内替身，只通过 Go 产品 API 与 RAG API 完成两份公开行业夹具的建库、上传、异步索引、索引状态/Chunk 数检查、非流式试问、真实答案、可信引用、请求 ID 传播和删除。

运行前在 `deploy/.env.local` 完整配置三类模型的 `BASE_URL`、`MODEL`、`API_KEY` 与 `HEALTH_URL`：`RAG_EMBEDDING_*`、`RAG_RERANKER_*`、`RAG_CHAT_*`。命令先做无网络预检；任何一项缺失或地址指向仓库 Mock 时会列出变量名并以失败结束，**不会**创建容器或调用模型。RAG 容器会调用这些 `HEALTH_URL`，所以地址必须能从 Docker 容器访问：宿主机服务请使用 `host.docker.internal`（Linux 已映射为 host-gateway）或实际可路由地址，而不是容器内的 `127.0.0.1`。

该检查使用独立的 `knowsphere-real-models` Compose 项目、PostgreSQL `15434`、Go API `18082`、RAG API `18102`，以及 `knowsphere_real_models_*` 数据卷；不会读写开发、测试或 T9 E2E 的数据库和数据卷。正常成功后会删除测试创建的知识库与文档，并停止容器但保留隔离卷；失败时也保留隔离卷用于定位。确认不再需要证据或排障数据时，才运行 `make rag-real-models-reset` 删除这些 T10 专用卷。

如果预检通过但 Compose 等待超时，先检查真实模型地址是否可从容器访问，再运行 `docker compose --project-name knowsphere-real-models --env-file deploy/.env.local --env-file deploy/env/real-models.env -f deploy/compose.real-models.yaml logs rag-api rag-worker`。日志与检查输出不得粘贴 API Key、原始文档或完整模型回答。
