# 项目上下文

> 本文件记录本项目的领域语言与术语。它是 `improve-codebase-architecture` / `diagnose` / `tdd` / `grill-with-docs` 等 skills 读取的"词汇表"——当输出里需要命名一个领域概念时，从这里取词，避免各自生造近义词。
>
> **不要在这里编造术语。** 只写已经真实存在于代码或对话里的词。如果项目结构暗示存在某个概念（例如脚手架里预留了 `src/modules/user/`），先不要假设它的业务含义——等业务含义在对话里浮现、并经 `/grill-with-docs` 确认后再补进来。

## 项目概览

- **产品名称**: 知域 KnowSphere（标准标识 `knowsphere`）
- **产品定位**: 通用可定制的行业知识问答与智能应用平台，面向政务及行业窗口场景。**本项目是正式目标产品，不是通用脚手架或模板项目。**
- **仓库类型**: monorepo
- **交流 / 输出语言**: 中文
- **产品架构**: React → Go Platform Backend → Python RAG Engine → PostgreSQL + pgvector → Embedding / Reranker / LLM。行业差异通过配置和知识数据表达，核心代码不绑定任何单一业务行业。
- **当前仓库职责**: React 管理与使用界面（`react-admin/`）+ Go 平台后台 REST API（`base-go-api/`）+ 独立 Python RAG Engine（`knowsphere-rag/`）。RAG Engine 已具备 V0.1 文档索引、Dense Retrieval、Rerank、问答、引用校验与 SSE 契约；索引与问答执行链已迁移为 Haystack `AsyncPipeline`，向量存取使用官方 `pgvector-haystack`。Go 通过内部 API 对接，不参与 RAG Pipeline 执行。
- **当前后端事实**: `base-go-api/` 是可运行的 Go 后端（Gin、配置、PostgreSQL 连接池、Goose、统一响应、CORS、可观测性与 Swagger），已迁移认证、角色、菜单、部门、用户、字典、系统配置、本地文件管理和日志管理接口。文件内容存于配置的本地根目录（开发 Compose 使用持久化 Volume），数据库仅保存元数据和相对路径；删除保持元数据软删，不删除物理内容。所有管理模块的成功写操作写入操作审计日志；登录日志与操作日志的查询、详情与清空接口已迁移，清空受 `system.log-clear-enabled` 配置门控，操作日志查询通过 LEFT JOIN sys_user 回填 operator_name。全部已迁移接口均有 HTTP 契约测试与 PostgreSQL 集成测试覆盖，Swagger 随实现同步生成。
- **脚手架占位内容**: 脚手架的"占位"示例（如 HelloWorld、UserTable、示例组件等）**不是真正的业务概念**，只是脚手架产物。真正的业务领域术语应来自后续的业务对话，而不是反向推导脚手架示例。

## 目录结构

```
/
├── react-admin/      # 前端（管理后台 SPA）
├── base-go-api/      # Go REST API（后端接口在此开发）
├── knowsphere-rag/   # Python RAG 执行服务
├── record/           # 项目过程记录
├── docs/
│   ├── adr/          # 架构决策记录（ADR）
│   └── agents/       # Agent skills 的仓库级配置
```

## 技术栈与演进状态

### 前端 react-admin
- 框架: React 19 + TypeScript + Vite 6
- 路由: react-router-dom v7
- 状态管理: Zustand
- 表单: react-hook-form + zod（@hookform/resolvers）
- 样式: Tailwind CSS + class-variance-authority + tailwind-merge
- 图标: lucide-react
- Lint: ESLint + typescript-eslint

### 当前后端 base-go-api（Go，唯一后端）

- 形态: 模块化单体（Modular Monolith），只提供 REST API；不提前拆微服务。
- Web: Gin；数据访问: GORM + Go 标准 `database/sql`；Schema: Goose migration。
- 长期兼容目标: PostgreSQL、MySQL、SQLite；首发运行与集成测试只承诺 PostgreSQL。MySQL、SQLite 必须在真实集成测试通过后才能宣称支持；在此之前仍应避免无必要的 PostgreSQL 特性。
- 配置: 使用 Koanf v2，覆盖顺序为默认值 → `config.yaml` → `config.{APP_ENV}.yaml` → `APP_` 环境变量；嵌套键使用双下划线（如 `APP_DATABASE__URL`）。数据库连接拆分为 URL、用户名和密码；基础配置与环境模板提交，实际环境 YAML 可保存凭据但不得提交 Git，详见 ADR-0005。
- API: 新建接口优先使用 `/api/v1/...`、统一响应/错误码/分页。Gin Handler 与 DTO 注释是文档来源，使用 `swaggo/swag` 生成并提交 Swagger 2.0 文档；Swagger UI 仅在开发环境开放。迁移既有前端接口时，以 ADR-0002 的兼容契约为准，暂保留既有 `/api/**` 路径，直到另有版本化决策。
- CORS: 默认允许跨域 Bearer Token 请求且不启用 Cookie 凭据；可通过精确 `allowed_origins` 配置收紧来源范围，不使用允许凭据的通配来源。
- 认证: 目标为 JWT 加数据库管理的动态角色和菜单关系；`ADMIN` 是内置角色，`admin`、`user` 只是角色示例。JWT 使用 HS256，密钥由运行配置提供，包含 `sub`、`jti`、`iat`、`exp` 并校验 `issuer`、`audience`，不包含角色或菜单。Gin middleware 首版只校验登录态，不按 `permissionCode` 拦截接口；会话持久化在 PostgreSQL `auth_session` 表中，JWT `jti` 用于校验和登出即时撤销；不引入 Redis、Casbin、ABAC、多租户权限或组织树数据权限。
- 可观测性: 使用 `log/slog` 记录 request_id、请求方法与路径、状态、耗时、user_id 和错误；`/health` 只检查进程存活，`/ready` 检查 PostgreSQL 并在不可用时返回 503，`/metrics` 不要求 JWT、仅通过内部网络或反向代理白名单供 Prometheus 抓取且不应用默认 CORS。业务审计日志须落库，不能由应用日志替代：middleware 将 request_id、IP、User-Agent 写入标准 `context.Context`，Service 显式记录审计，Repository 持久化；认证记录成功与失败登录，其他操作仅在业务成功后记录。
- 其他目标组件: 本地文件系统加 Docker Volume（文件服务与存储实现解耦）、Excelize、Docker 与 Docker Compose；不提前引入 Kubernetes、OpenTelemetry tracing、Redis 分布式锁或微服务治理基础设施。

详细的取舍、替代方案与重新评估条件见 [ADR-0004](docs/adr/0004-backend-architecture-and-database-strategy.md)。

## Go 后端架构约定（目标实现必须遵守）

### 初始目录布局

```text
base-go-api/
├── cmd/api/                 # HTTP 服务入口
├── cmd/migrate/             # 显式 Goose migrate 命令
├── configs/                 # 基础配置与环境模板；实际环境 YAML 不提交
├── migrations/              # Schema 与 seed migration
├── docs/                    # 提交的 Swagger 生成文件
├── internal/app/            # 依赖组装与路由注册
├── internal/config/         # Koanf 配置加载
├── internal/platform/
│   ├── database/            # GORM、连接池、方言隔离
│   └── http/                # 统一响应、错误和通用 middleware
└── internal/auth/           # 首个业务模块
```

测试与被测模块同目录放置为 `*_test.go`；不创建全局 controller/service/repository 目录。

### 模块与依赖

- 代码优先按业务模块组织，而不是把 controller/service/repository/entity/dto 分散为全局技术目录。模块按需包含 `handler.go`、`service.go`、`repository.go`、`dto.go`、`model.go`；不为形式补齐空文件。
- 推荐边界为 `Handler → Service → Repository → GORM → database/sql → 数据库`。依赖在 `internal/app` 或实际 composition root 手工组装：Config → Database → Repository → Service → Handler → Router。
- Handler 只处理 HTTP 参数、DTO、参数校验、状态码和 API response；不写业务逻辑、不直接访问数据库。
- Service 使用 `context.Context`，负责规则、校验、状态流转和编排；不依赖 Gin Context、GORM 或具体数据库。简单审批以 `Approve()`、`Reject()` 等明确方法表达，不使用万能 `UpdateStatus()`。
- Repository 负责查询、持久化和事务中的数据库操作。普通模块可直接使用含 `db *gorm.DB` 的具体 Repository；仅在确有多实现或跨模块能力边界时定义 interface。禁止 Java 式空壳 `RepositoryImpl`、Factory。
- 不使用 Fx、Dig、Wire、Service Locator、业务 Singleton 或全局 Service。基础设施在启动时创建一次并通过依赖传递共享。

### 数据库与 Migration

- 业务查询优先采用 PostgreSQL、MySQL、SQLite 均稳定支持的 CRUD、普通事务、WHERE/JOIN/GROUP BY/ORDER BY、LIMIT/OFFSET、普通索引/唯一约束/外键、聚合、LIKE/IN/NULL 及基础标量类型。
- 不要让 JSONB、ARRAY、ILIKE、RETURNING、DISTINCT ON、扩展、专属 UUID、MySQL ENUM/函数/UPSERT、专属全文搜索或存储过程扩散到业务层。确有需要时，隔离在 infrastructure/database 或 Repository 层，并记录原因、提供针对性测试；驱动判断不得进入 Handler 或 Service。
- 启动时只创建一个 GORM DB；通过 `gormDB.DB()` 获取并配置同一个 `*sql.DB` 的连接池（MaxOpenConns、MaxIdleConns、ConnMaxLifetime、ConnMaxIdleTime）。Repository/Service 持有的是池化 DB 句柄，不是固定 TCP 连接；不另引入连接池框架。
- Schema 变更必须随代码提交版本化 Goose migration。生产环境和 API 进程均不自动执行 migration 或 `AutoMigrate()`；部署前由独立的 `migrate up` 步骤执行，Docker Compose 使用一次性 migrate 服务并在成功后启动 API。本地开发也执行相同的显式命令。表、索引和约束与管理员、根部门、`ADMIN`、菜单、字典、系统配置等内置数据分属独立 migration；种子数据只执行一次，不由 API 自动补种。优先公共 DDL，仅在语法确有差异时增加方言 migration，避免复制三套相同文件。
- 实体主键延续现有接口的数据形态，使用数据库生成的 `int64` 数值 ID；PostgreSQL 通过 identity/sequence 生成，业务层不得依赖具体方言语法，也不在迁移中切换为 UUID。
- 数据库兼容意味着真实集成测试通过，不只是能建立连接。首发只验证 PostgreSQL；后续 MySQL、SQLite 验收范围为 CRUD、事务、分页、排序、普通 JOIN/聚合、权限、审批与审计日志。
- 单元测试不连接数据库；PostgreSQL 集成测试使用 Docker 提供的临时隔离实例，并验证 migration、Repository 与认证会话。自动化测试不得连接实际部署 DSN 或其数据。

### 部署数据库拓扑

- 开发 Docker Compose 启动独立的 PostgreSQL 命名 volume，再依次运行 migrate 与 API；该数据库只绑定本机端口。
- 实际部署通过外部 PostgreSQL 运行配置执行 migrate 与 API，不依赖 Compose 数据库容器。

### 运行时约定

- 少量定时任务优先 `time.Timer`/`time.Ticker`，只有需要 cron 表达式才引入轻量库。多实例互斥不能把 PostgreSQL advisory lock 当通用方案；需要时另行设计 lock table、lease 或唯一任务键加事务/超时。
- 新依赖必须说明解决的真实问题；不得为“以后可能需要”预先引入服务注册、RPC、配置中心、分布式事务、MQ、Redis、Gateway 或 Kubernetes。未来拆分时，由业务模块自然演变为 REST 服务，Gateway 再保持外部 URL 兼容。

## Agent 开发规则

1. 先理解现有模块边界，优先在既有模块内完成改动；不要随意新增抽象层或修改 generated code。
2. Handler 不直接操作数据库，Service 不依赖 Gin Context、GORM 或具体数据库，Repository 负责数据访问。
3. 数据库专属能力必须局部化；修改 Schema 必须增加 migration；修改 REST API 必须同步 Swagger/OpenAPI 或契约文档。
4. 不创建业务 Singleton、全局 Service，或未被需求证明的复杂架构。
5. Go 服务落地后，完成改动至少依次执行 `go fmt ./...`、`go test ./...`、`go vet ./...`、`golangci-lint run`；若环境或项目尚不具备某命令，必须说明原因和未执行项。

## 现状与目标差异

- Go 服务已具备 Gin、GORM、Goose、Prometheus、`log/slog`、Koanf、Docker Compose、Swagger 与 JWT 会话认证能力，并可执行格式化、测试与静态检查；Excelize 及其余业务模块仍按 Issue 顺序实施。
- ADR-0002 规定的既有 `/api/**`、响应结构和 Bearer Token 外部契约已实现；与新接口 `/api/v1` 规范并存时，迁移兼容优先。
- RAG Engine 已实施 ADR-0008：Haystack `AsyncPipeline` 是索引、检索和问答的核心编排入口；文件转换、分块、Embedding、Chat、Document Writer 和 pgvector Retriever 优先使用官方组件。旧 `rag.chunk` 表、手写向量 SQL 及项目自有 Embedding/Chat Client 已退役；仅本地 Reranker 和 KnowSphere 产品规则保留小型适配组件。

## 已知领域术语

| 术语 | 同义词 / 禁用词 | 定义 |
| --- | --- | --- |
| 操作审计日志 | 操作日志（查询功能名称）、技术日志 | 对管理模块一次成功写操作的业务记录，标识执行者、请求及被操作资源。 |
| RAG Profile | RAG 策略、Pipeline 配置 | Python RAG Engine 拥有的、不可变且可版本追溯的索引、检索和生成策略集合；Go 记录产品知识库选择的 Profile ID 与版本。 |
| 知识库执行投影 | RAG 知识库、知识库副本 | Python RAG Engine 按 Go 生成的同一 `kb_` 稳定 ID 保存的知识库执行侧记录；它承载索引与问答所需状态，不是产品知识库的事实源。 |
| 知识文档 | 系统文件、RAG 文档 | Go 拥有的、归属于一个产品知识库并引用原始文件资产的知识对象；Go 与 RAG 使用同一 `doc_` 稳定 ID，RAG 仅保存其执行投影。 |
| 索引状态投影 | 任务状态副本 | Go 为知识文档保存的最后已知 RAG 索引状态；RAG 是执行状态事实源，Go 通过轮询非终态任务和定期对账更新该投影。 |
| 产品生命周期 | 索引状态 | 知识文档在 Go 中的产品存在状态，取值为 `active`、`deleting`、`deleted`；它与 RAG 索引是否完成相互独立。 |
| 知识库试问 | 应用问答、正式会话 | 授权管理员直接选择一个或多个知识库进行的无会话非流式问答，用于验证知识内容与索引效果；它不创建应用、会话或消息。 |
| 联合知识库试问 | 合并回答、部分试问 | 一次针对 1–10 个知识库的知识库试问；所有选中知识库必须已成功索引且检索配置兼容，否则整次拒绝，不跳过任一知识库。 |
| 知识管理 | 管理员知识工作台、RAG 管理 | 面向知识运营的产品管理域，包含知识库管理和知识库试问；知识文档始终归属于具体知识库。 |
| 管理员知识工作台 | 单一菜单、终端问答、用户聊天页 | 面向 `ADMIN` 交付知识管理闭环的首版工作区域；它是一组管理任务的交付范围，不是单一菜单或新的领域对象。 |
| 应用管理 | 知识管理、AI 配置 | 管理终端问答应用及其自有 Prompt 和回答模板的产品管理域；应用可关联可复用的知识库，但不拥有知识库。 |
| AI 配置 | 应用管理、RAG 管理 | 管理平台级、可复用且可追溯的模型配置和 RAG Profile 的产品管理域；它不承载应用自有的 Prompt 或回答模板。 |
| RAG Profile 切换 | 知识库普通编辑 | 明确改变产品知识库所选 RAG Profile 的独立管理命令；它不属于名称或描述编辑，并可能要求重建索引。 |
| RAG 能力状态 | 服务就绪状态 | RAG 对索引、问答、Worker 和 Reranker 等运行能力的分别报告；它不等同于进程存活或数据库基础就绪。 |
| 知识库索引版本 | 知识库版本 | 使用同一 Embedding 模型、维度和 RAG Profile 构建的知识库可检索版本；任一时刻只有一个活动版本。 |
| 文档索引版本 | 文档版本 | 同一文档在某个知识库索引版本中的一次完整索引结果；重索引完成后原子替换活动结果。 |
| 索引 Pipeline | 索引链路 | 由 Haystack 编排的文件转换、切分、文档向量化与向量写入流程。 |
| 问答 Pipeline | 查询 Pipeline、RAG Pipeline | 由 Haystack 编排的问题改写、问题向量化、检索、重排、资料不足门控、Prompt 构建、生成与引用校验流程。 |
| 资料不足门控 | 拒答门、Evidence Gate | 检索结果未达到 RAG Profile 阈值时直接返回资料不足且不调用 Chat 模型的规则。 |
| Reranker 降级 | 重排降级 | RAG Profile 未要求强制重排时，Reranker 故障后继续使用向量排序并显式标记降级的行为。 |

## 产品领域约定（目标架构）

以下约定面向后续产品能力建设，当前代码尚未全部实现，标注为"目标"而非现状：

- **应用（App）与知识库（Knowledge Base）是不同领域对象**：应用是面向终端用户的问答入口与配置载体；知识库是可复用的知识数据集合。
- **一个应用可以关联多个知识库**；**一个知识库可以被多个应用复用**。
- **知识文档与文件资产分离**：知识文档由 Go 管理知识库归属、索引状态和产品生命周期，并引用现有文件模块保存的原始内容；RAG 使用同一 `doc_` ID 保存索引执行数据，不把文件资产或文档产品关系作为事实源。
- **原始文件通过受控流传输**：Go 从其拥有的文件资产读取内容，并通过内部 multipart 请求将统一的 `kb_`、`doc_`、文件内容和幂等键交给 RAG；RAG 只保存索引所需副本，不读取 Go 的宿主机路径。
- **索引状态使用拉取式对账**：RAG 提供知识文档和索引任务状态查询；Go 保存最后已知索引状态，轮询 `queued`、`running` 等非终态任务并定期对账，终态 `succeeded` 或 `failed` 必须携带 Chunk 数或稳定错误信息。
- **产品权限只在 Go 执行**：浏览器只访问 Go；Go 校验用户、应用与知识库权限后，把允许访问的 `kb_` 列表传给 RAG。RAG 只验证服务级内部凭据，不保存或重复判断用户、角色和应用权限。
- **跨服务写入最终一致**：Go 先提交产品知识库或知识文档，再使用同一资源 ID 和幂等键调用 RAG；调用失败时保留产品记录与原始文件，记录失败阶段并通过重试和对账恢复，不伪造跨数据库事务。
- **第一阶段问答是知识库试问**：授权管理员可以选择一个或多个兼容知识库执行无会话非流式问答；本阶段不创建应用、应用—知识库绑定、会话、消息或 SSE 入口。
- **第一阶段知识能力仅限管理员**：知识库、知识文档、索引操作和知识库试问只允许内置 `ADMIN` 角色；本阶段不新增知识库级 ACL，也不向所有登录用户开放。
- **文档生命周期与索引状态分离**：Go 分别保存 `active/deleting/deleted` 产品生命周期，以及 `pending/queued/running/succeeded/failed` 索引状态投影；失败同时保存稳定的阶段、错误码和可安全展示的错误消息。
- **索引任务使用租约恢复**：RAG Worker 领取任务时保存租约截止时间和尝试次数；`running` 任务租约过期后可重新入队，超过最大尝试次数后进入 `failed` 并记录稳定错误，Go 不通过重复创建文档来恢复 Worker 故障。
- **知识文档使用可重试删除**：Go 先把知识文档标记为 `deleting`，再以固定 `doc_` ID 重试 RAG 的幂等删除；RAG 清理向量、索引副本和执行记录后确认，Go 才把产品记录标记为 `deleted`。
- **第一阶段文件资产与知识文档一对一**：每个知识文档拥有一个专属文件资产，不跨文档复用；知识文档删除完成后软删除对应文件元数据，物理内容继续遵循现有文件存储保留策略。
- **非空知识库禁止删除**：只要知识库仍有未进入 `deleted` 的知识文档，Go 就拒绝删除知识库；本阶段不实现跨服务级联删除。
- **联合试问全有或全无**：任一所选知识库没有成功的活动索引，或 Profile、Embedding 模型及维度不兼容时，整次试问失败并列出问题知识库，禁止静默跳过或按输入顺序选择部分知识库。
- **RAG 基础就绪与能力状态分离**：基础就绪检查数据库、pgvector、Alembic head、必需表和内部凭据；索引、问答、Worker 与 Reranker 的可用或降级情况通过独立能力状态报告，未配置模型不能被描述为对应能力可用。
- **行业差异通过配置和知识数据表达，禁止写死行业判断**：核心代码不得出现 `if industry == "veteran"` 一类判断，退役军人、房地产、税务、社保等场景差异由知识库、Prompt、检索策略与业务规则配置承载。
- **Python RAG Engine 是独立服务**（`knowsphere-rag/`）：它与 Go 服务同属本 monorepo，但独立构建、镜像、数据库迁移和部署；负责文档解析、切片、Embedding、向量检索、Rerank、Prompt 构建、LLM 调用与引用生成。Go 平台后台通过内部 API 对接，不在 Go 工程内实现 RAG。
- **Haystack 是 RAG 核心编排框架**：索引 Pipeline 与问答 Pipeline 必须由 Haystack `AsyncPipeline` 执行；通用能力优先使用官方 Component 和集成，KnowSphere 自定义 Component 只承载资料不足、Reranker 降级、版本可见性和引用校验等产品规则。
- **RAG Profile 是 Pipeline 配方而不是任意拓扑**：Pipeline 图由 Python 代码构建，RAG Profile 只提供允许配置的参数；每个不可变 Profile 版本对应可缓存的 Pipeline。联合检索首版要求所有知识库活动索引使用相同 Profile ID/版本、Embedding 模型别名和维度。
- **RAG Profile 归 Python、选择关系归 Go**：第一阶段仅使用预置的不可变 RAG Profile；Go 在产品知识库中记录所选 Profile ID/版本，创建或更新知识库执行投影时由 RAG 校验该引用，不允许 RAG 静默替换为其他版本。
- **服务标识约定**：前端 `knowsphere-web`，Go 后台 `knowsphere-api`，Python RAG 服务 `knowsphere-rag`。
- **数据所有权**：Go 是产品知识库的事实源并生成统一的 `kb_` 稳定 ID；Python 使用同一 ID 保存知识库执行投影，并管理 `rag` Schema 中的索引与问答执行数据。两侧不能同时拥有或修改同一核心数据。

## 边界与职责约定（已确认）

- **前端改动范围**: `react-admin/src/**`，不要新建顶层 `src/`。
- **后端改动范围**: `base-go-api/**`，不要在仓库根目录新建散落的 Go `src/`。
- **RAG 改动范围**: `knowsphere-rag/**`；RAG 服务使用其自身的 `src/`、测试、迁移和部署目录，不修改 Go 或前端以实现 RAG Pipeline。
- **脚手架结构参考**: 只看单个子模块，不要批量扫目录。
- **架构参考**: 只在 `docs/` 或 `experience/` 下找摘要。

## 何时本文件需要更新

以下信号之一出现时，应触发本文件（和/或 `docs/adr/`）的更新，通常由 `/grill-with-docs` 完成：

- 业务对话里**首次出现**一个项目通用名词（例如"训问""任务单"）。
- 两个模块对同一个概念使用不同名字——应在这里趋向统一。
- 某次架构决策被沉淀下来（例如"为什么选 Zustand 而非 Redux"）——应写进 `docs/adr/`。

---

_本文件最初由 `/setup-matt-pocock-skills` 与 `/grill-with-docs` 协作初始化。后续每一条术语都应该有可追溯的业务来源。_
