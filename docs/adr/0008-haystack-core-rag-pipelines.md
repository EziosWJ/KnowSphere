# ADR-0008：Haystack 作为 RAG 全流程核心编排框架

## Status

Accepted（2026-08-12）

本 ADR 细化 ADR-0007 中“V0.1 使用 Haystack”的决定；两者冲突时，以本 ADR 对 Haystack 编排、向量存储和模型接入的规定为准。

## Context

`knowsphere-rag` 已实现文档索引、Dense Retrieval、可选 Query Rewrite、Rerank、资料不足回答、非流式问答、SSE 与引用校验，但当前由应用服务顺序调用自定义 Parser、Chunker、HTTP Client 和 PostgreSQL Repository。Haystack 仅用于 PDF、DOCX 与文本转换，因此“使用 Haystack”尚未成为真实的框架边界，组件连接、分支、可替换性与 Pipeline 测试能力也未被利用。

KnowSphere 需要让 Haystack 承担完整 RAG 执行编排，同时继续保证产品层的不可变 RAG Profile、索引版本隔离、资料不足门控、Reranker 降级、引用可信度、显式 migration 和既有 API/SSE 契约。框架接管执行流程不等于让框架管理鉴权、任务生命周期或产品数据所有权。

## Decision

### 编排边界

索引与问答执行路径统一由 Haystack `AsyncPipeline` 编排。FastAPI Handler 只负责鉴权、请求/响应契约和 SSE 传输；Application 层负责解析活动知识库索引、取得不可变 RAG Profile 对应的 Pipeline 并映射领域结果，不再手工顺序编排 RAG 步骤。

Pipeline 图由 Python Factory 构建；包含 Profile 差异的索引、检索 Pipeline 按 `(profile_id, profile_version)` 缓存，外层回答 Pipeline 拓扑固定并复用检索结果中已解析的 Profile 参数。RAG Profile 保存切分、召回、阈值、开关、上下文预算和生成参数，不保存任意 Pipeline 拓扑，也不保存服务地址、密钥、超时或并发限制。运行配置继续管理模型与数据库端点。

Haystack `Document` 是索引转换之后和问答检索之后的标准数据载体。通用能力优先使用 Haystack 官方 Component 或官方维护的集成；只有框架没有直接表达 KnowSphere 产品规则时才实现小型自定义 Component。

### 索引 Pipeline

索引 Pipeline 固定为：

1. `FileTypeRouter` 按已允许的 PDF、DOCX、TXT 与 Markdown 类型路由。
2. `PyPDFToDocument`、`DOCXToDocument`、`TextFileToDocument` 与 `MarkdownToDocument` 转换为 Haystack `Document`；第一版不自动执行 `DocumentCleaner`，避免改变政务材料中的编号和格式语义。
3. 官方 `DocumentSplitter` 负责生成 Chunk；它使用项目提供的中英文 token 识别函数，`split_length` 与 `split_overlap` 来自 RAG Profile。
4. 官方 `OpenAIDocumentEmbedder` 调用 OpenAI-compatible Embedding 服务，把 `title` 与 Chunk 正文共同作为向量输入；没有标题时仅使用正文。
5. 官方 `DocumentWriter` 写入 `PgvectorDocumentStore`。

问题向量化使用同一服务、模型和维度的 `OpenAITextEmbedder`。标题是否参与向量化属于索引语义；该规则或 Embedding 模型、维度发生变化时必须创建新的知识库索引版本并完整重建，禁止混用旧向量。

每个 Chunk 的 Haystack Metadata 至少包含 `knowledge_base_id`、`knowledge_base_index_version`、`document_id`、`document_index_version`、`ordinal`、`title`、`page` 和 `source_filename`。这些字段用于版本可见性、受限过滤和可定位引用。

### pgvector 标准集成与数据生命周期

向量文档使用官方维护的 `pgvector-haystack` 集成：`PgvectorDocumentStore`、`DocumentWriter` 与 `PgvectorEmbeddingRetriever`。不再自行实现 Chunk 的向量写入和相似度 SQL。

Document Store 使用既有 PostgreSQL 的 `rag` Schema 和专用 `haystack_documents` 表，余弦相似度与 HNSW 参数受版本化 migration 管理。运行时设置 `create_extension=false`、`recreate_table=false`；API、Worker 和 Document Store 初始化不得隐式迁移、重建或删除表。

V0.1 的 `haystack_documents.embedding` 固定为当前已验收模型的 1024 维；一次部署不允许把其他维度写入该表。未来变更 Embedding 维度时，需先增加新的 migration/Document Store 表并完成 copy-on-write 重建，不在运行时动态建表。

Haystack 只拥有 Chunk、向量及其 Metadata 的存取。KnowSphere Repository 继续拥有知识库、RAG Profile、原始文档、索引任务、文档索引版本、知识库索引版本和检索追踪。

重索引继续采用 copy-on-write：新版本文档先写入 Document Store，检索 Metadata Filter 仍只允许活动版本；全部写入成功后，KnowSphere 在事务中切换活动版本和任务状态。失败版本不可见，并按版本 Metadata 清理已写入的 Haystack Documents；旧活动版本继续服务。旧 `rag.chunk` 表和手写检索实现只在迁移验收期保留，完成回归与回退验证后由独立 migration 和代码变更删除，不进行长期双写。已有旧索引的部署必须先升级到新 Document Store migration、完成全量重索引，再执行删除旧表的 migration；删除 migration 在旧表非空时中止，禁止静默丢失索引。

### 问答 Pipeline

问答 Pipeline 固定包含以下步骤：

1. Query Rewrite 默认关闭，由 Profile 开启；使用 `ChatPromptBuilder` 与 `OpenAIChatGenerator`，失败或空结果时回退原始问题。原始问题用于最终回答，改写结果只用于检索和重排。
2. `OpenAITextEmbedder` 生成查询向量。
3. `PgvectorEmbeddingRetriever` 按知识库及其活动索引版本、受限业务 Metadata 和 `top_k` 召回文档。
4. 自定义分数过滤 Component 应用 `min_vector_score`。
5. 本地 Reranker Component 通过 `/v1/rerank` 调用 vLLM；llama.cpp 是相同契约的低资源替代。首选模型为 `BAAI/bge-reranker-v2-m3`。非强制模式失败时返回原向量排序并标记 `reranker_degraded=true`；强制模式失败时终止请求。
6. 官方 `ConditionalRouter` 实现资料不足分支：过滤后无证据时返回固定资料不足回答，且不得调用最终 Chat 模型。
7. 自定义 Context Component 按重排顺序和 `context_max_tokens` 选择完整 Chunk，并分配请求级 `[cN]`。
8. 官方 `ChatPromptBuilder` 与 `OpenAIChatGenerator` 生成回答；非流式和流式使用同一 Pipeline 定义。
9. 自定义 Citation Validator 删除不存在的引用编号并返回可定位引用。回答没有有效引用时第一版仍可返回，但必须记录该情况。

Embedding 与 Chat 不再通过项目自有 HTTP Client 调用；模型兼容性验证通过后由 Haystack 官方 OpenAI Component 统一处理。Rerank 尚无可配置本地 vLLM/llama.cpp 地址的通用官方 Component，因此保留最小自定义适配器。

### 联合检索、API 与流式契约

一次联合检索的所有活动知识库索引必须使用相同的 RAG Profile ID/版本、Embedding 模型别名和维度；不兼容时返回明确错误，禁止根据输入顺序静默选择第一个知识库的配置。

既有 `/v1/retrieval`、`/v1/chat` 与 `/v1/chat/stream` 请求和响应保持兼容。SSE 事件顺序继续为 `status → retrieval → rerank → citation → token* → done`；异常以终止 `error` 事件结束，客户端断开时取消下游生成。Haystack 流式回调产生 token，FastAPI 只负责 SSE 编码与断连处理。

### 验证策略

验证分为以下可观察 seam：

- 模型契约测试：Mock OpenAI-compatible Embedding/Chat 与 vLLM-compatible `/v1/rerank`，验证请求、响应、流式 token、超时和错误映射。
- Component/Pipeline 测试：验证组件连接、Profile 参数、Query Rewrite 回退、Reranker 降级/强制失败、资料不足不调用 Chat、标题参与 Embedding、Context 预算和引用校验。
- PostgreSQL + pgvector 集成测试：在隔离测试库显式执行 migration，验证 DocumentWriter、Metadata Filter、活动版本隔离、HNSW 检索、失败清理和原子可见性。
- API/SSE 契约测试：保持现有 JSON、错误结构、鉴权、事件顺序、终止语义与断连取消。
- 固定评测集回归：退役军人资料与房地产资料必须使用同一核心 Pipeline，通过 Profile 和知识数据表达差异；迁移前后记录召回、重排、引用和资料不足基线。

## Consequences

正向影响：

- Haystack 成为真实且唯一的 RAG 执行编排入口，组件输入输出和分支可独立测试、替换与可视化。
- 官方 Embedding、Generator、pgvector Document Store、Retriever 与 Writer 减少自维护协议和 SQL。
- KnowSphere 的索引版本、安全、审计和引用规则仍有清晰所有权，不受框架内部数据模型支配。
- vLLM 与 llama.cpp 通过相同本地 Rerank 契约替换，不改变 Pipeline 拓扑。

代价与约束：

- 新增 `pgvector-haystack` 集成依赖，并需跟踪其表结构和 Haystack 版本兼容性。
- 标题参与 Embedding 和新 Document Store 表要求现有知识库完整重建索引。
- Reranker 降级、Context 预算、版本可见性与引用校验仍需维护自定义 Component。
- Haystack Document Store 写入与 KnowSphere 状态切换属于两个提交阶段；必须依靠活动版本过滤、失败补偿和集成测试保证用户看不到半成品。

## Alternatives Considered

- **只把现有 Service 包装成一个 Haystack Component**：框架无法观察和编排内部步骤，未达到核心编排目标，未采用。
- **保留手写 pgvector Repository，仅用 Haystack 编排**：能降低迁移风险，但重复官方 `PgvectorDocumentStore` 与 Retriever 能力，未采用为最终状态。
- **为现有 `rag.chunk` 实现自定义 Document Store**：能保持单表事务设计，但维护成本高且降低官方组件互操作性，未采用。
- **使用 TEI 作为 Reranker 服务**：Haystack 有直接组件，但目标本地运行时为 vLLM 或 llama.cpp，二者已提供统一 `/v1/rerank`；不强制引入第三种模型服务。
- **将任意 Pipeline YAML 暴露为产品配置**：灵活但会扩大安全、兼容和运维风险；首版由代码固定拓扑，未采用。
- **同时引入 Hybrid Search、Agent、OCR 或多模态**：会混淆本次框架迁移的质量基线，继续保持在范围外。

## Revisit Conditions

出现以下情况时重新评估本 ADR：

- `pgvector-haystack` 无法满足活动版本过滤、显式 migration 或生产性能要求。
- vLLM/llama.cpp 的 Rerank 契约不再兼容，或 Haystack 提供可配置本地端点的官方通用 Ranker。
- 产品需要由管理员编排多种 Pipeline 拓扑，而不仅是调整 RAG Profile 参数。
- 引入 Hybrid Search、多模态检索或 Agent，现有固定问答 Pipeline 无法表达新的执行图。
