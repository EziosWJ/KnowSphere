# ADR-0007：通用 RAG Engine V0.1 架构与边界

## Status

Accepted（2026-08-03）

Haystack 的核心编排、标准 pgvector 集成与模型组件边界由 [ADR-0008](0008-haystack-core-rag-pipelines.md) 细化；相关内容冲突时以 ADR-0008 为准。

## Context

知域需要面向不同政务及行业窗口场景提供知识问答能力。行业差异必须由知识库、Metadata、Prompt 和 RAG Profile 表达，核心执行代码不能包含行业分支。

现有仓库已有 React 前端与 Go 平台后台。RAG 执行链路涉及文档解析、向量化、检索、重排、生成、引用与流式传输；将它拆散到 Go 与 Python 两侧会增加调试和演进成本。本 ADR 记录 V0.1 的已确认工程边界，不替代后续 Go 平台的产品、权限、配置中心和文件生命周期设计。

## Decision

### 服务边界与工程形态

在 monorepo 根目录创建 `knowsphere-rag/`。它是独立的 Python 服务，拥有自己的依赖锁定、Docker 镜像、Alembic migration 和测试；不嵌入 `base-go-api/`。本地跨服务 Compose 编排唯一归属根目录 `deploy/`，避免 Go 与 RAG 各自维护可运行 Compose 而发生端口、卷和环境变量漂移。

V0.1 使用 Python 3.12、uv、FastAPI 与 Haystack。服务按 `api`、`application`、`domain`、`pipelines`、`infrastructure`、`bootstrap` 分层：HTTP 路由不直接访问数据库或编排 RAG，领域层不依赖 FastAPI、Haystack 或具体模型厂商。

一旦请求进入 RAG 服务，Python 完成整个 Pipeline，直到返回 JSON 或 SSE。后续 Go 只通过稳定内部 API 调用，不参与执行过程中的往返编排。

### 数据库、数据所有权与迁移

RAG 使用 PostgreSQL + pgvector，不引入 Qdrant、Elasticsearch、Redis、消息队列或对象存储。Python 拥有独立的 `rag` Schema 和仅限该 Schema 的运行时数据库权限；Go 管理产品层数据，两者以稳定资源 ID 关联，不能同时修改同一核心表。

RAG 表由 Alembic 版本化管理。扩展、Schema、表、索引和约束通过独立 migration 步骤执行；API 启动不自动建表或升级。开发 Compose 固定 PostgreSQL/pgvector 镜像版本，并按数据库、migration、API 的顺序启动。

对外资源 ID 使用带类型前缀的 ULID，例如 `kb_`、`doc_`、`chunk_`、`job_` 和 `req_`。

RAG Profile 持久化并使用不可变版本。知识库引用默认 Profile；服务地址、密钥、超时和并发限制属于运行配置，不写入 Profile。Embedding 模型或维度变化时，重建整个知识库索引版本，成功后原子切换活动版本；任何一次检索都不得混用不同版本的数据。多知识库联合检索仅支持相同 Embedding 模型别名和维度。

### 文档与索引任务

V0.1 支持 PDF、DOCX、TXT、Markdown 的基础文本；扫描 PDF、OCR、多模态和复杂表格理解不在范围内。服务通过 multipart 接收上传文件并保存本地副本；路径导入仅限内部 API Key 和配置的白名单目录。后续 Go 接入后，产品原始文件归 Go 所有，RAG 通过受控文件传输取得索引副本。

文档内容哈希由服务端以 SHA-256 计算。同一知识库、相同内容、相同 Index Profile 版本的重复提交复用既有结果；`Idempotency-Key` 防止客户端重试重复创建。显式 reindex 永远生成新的文档索引版本。

索引使用持久化任务表和服务内单 Worker，不引入 MQ 或分布式 Worker。删除文档时，在同一数据库事务中删除 Document、Chunk 与向量；数据库提交后尽力删除物理副本。重索引以 copy-on-write 方式构建，完成后原子切换，旧版本随后清理。

### 检索、生成与模型服务

首版检索链路为：可选 Query Rewrite → Query Embedding → pgvector Dense Retrieval → 受限 Metadata Filter → Rerank。V0.1 不实现 Hybrid Search。向量默认使用余弦距离和 HNSW 索引；实际参数基于固定评测集调优。

Query Rewrite 默认关闭，仅由 Profile 开启；故障时使用原 Query。Reranker 默认允许降级为向量排序，并必须在响应、SSE 和日志中标识；Profile 可要求 Reranker 故障直接失败。

Context 按 Rerank 顺序纳入完整 Chunk，默认最大 6000 tokens，具体值由 Profile 配置并受所选 LLM 上限校验。没有满足检索门槛的证据时，服务直接返回资料不足回答，不调用 LLM。

Embedding、Reranker 和 Chat 模型均通过异步 HTTP Client 端口访问。Embedding 与 Chat 优先兼容 OpenAI API 风格，Reranker 使用独立适配器。服务配置超时、并发上限和有限重试；不在 V0.1 引入熔断器或服务治理框架。

### API、安全与可观察性

RAG API 使用 `/v1`，成功响应直接返回资源 JSON；错误使用 HTTP 状态码与 `{request_id, error}` 结构。除 `/health`、`/ready` 外，V1 API 必须通过 `X-API-Key` 进行内部鉴权。

流式问答使用 `POST /v1/chat/stream` 与 SSE，事件顺序为 `status → retrieval → rerank → citation → token* → done`；异常发送终止事件 `error`。客户端断开时取消下游生成。

Context 中的证据使用请求级引用 ID，例如 `[c1]`。服务端校验模型产生的引用，只返回可定位到 Document/Chunk 的引用，禁止伪造来源。

每次请求持久化最小追踪信息：请求 ID、Profile 版本、模型别名、阶段耗时、结果状态、候选 ID/分数和错误阶段。原始 Query、Rewrite、Chunk 正文、Context、Prompt 等完整调试数据仅在 `debug=true` 时脱敏后短期保存。日志不得记录密钥、密码或未经处理的敏感正文。

### 测试策略

测试分为单元、Haystack Component/Pipeline、PostgreSQL + pgvector 集成、API/SSE 契约四层。默认 CI 使用 Mock 模型服务；真实模型端到端检查只在受控环境运行。验收必须使用退役军人资料和房地产资料两套固定夹具，且第二套资料不得要求修改核心 Pipeline 代码。

## Consequences

正向影响：

- RAG 核心能力可独立交付、调试、评测和部署。
- Go 产品层与 Python 智能执行层的数据和运行时边界明确。
- 行业切换依赖 Profile、知识库与 Metadata，不依赖行业代码分支。
- 索引版本、引用和调试追踪为后续质量治理提供稳定基础。

代价：

- monorepo 需要维护第三套依赖、镜像和测试工具链。
- Profile 或 Embedding 变更可能触发整库重建。
- V0.1 本地文件副本与后续 Go 文件所有权之间需要定义受控传输契约。
- HNSW 的内存、检索质量和 Metadata Filter 行为必须以评测集持续校准。

## Alternatives Considered

- 将 RAG 实现在 Go，或让 Go/Python 在每个查询中来回调用：会切断 Pipeline、增加调试复杂度，未采用。
- Python 服务单独放在仓库外：边界清晰但增加跨仓库协作和版本协调成本，未采用。
- 直接实现 Hybrid Search、多模型混检、Agent 或 MQ：超出 V0.1 的验证范围，未采用。
- API 启动自动迁移、同步长文档索引或 FastAPI 临时 BackgroundTask：不可审计或无法可靠恢复，未采用。
