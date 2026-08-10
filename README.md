# 知域 KnowSphere

> 知域（KnowSphere）——通用可定制的行业知识问答与智能应用平台。

知域是一套面向政务及行业窗口场景的通用知识问答与智能应用平台。系统通过**应用、知识库、Prompt、RAG 策略、模型配置和回答模板**等可配置能力，为退役军人、房地产、税务、社保等不同业务场景提供可追溯、可调试、可扩展的智能问答服务。

本项目**不是通用脚手架或模板项目**，而是知域 KnowSphere 正式产品的代码基础。行业差异通过配置和知识数据表达，核心代码不绑定任何单一业务行业。

## 产品定位

- **通用**：不绑定退役军人、房地产、税务或社保等单一行业，通过配置知识库、Prompt、检索策略、回答模板和业务规则，适配各类政务与行业窗口场景。
- **可定制**：应用、知识库、Prompt、RAG 策略、模型配置等均可在平台内配置。
- **可扩展**：业务模块、行业知识库与检索策略可持续叠加，RAG 能力通过独立服务演进。

## 总体架构

```text
React
  ↓
Go Platform Backend
  ↓
Python RAG Engine
  ↓
Haystack
  ↓
PostgreSQL + pgvector
  ↓
Embedding / Reranker / LLM
```

## 当前仓库职责

当前仓库承载知域的 **React 前端**、**Go 平台后台**，以及将以独立服务形态建设的 Python RAG Engine：

- `react-admin/`：React 管理与使用界面（SPA）
- `base-go-api/`：Go 平台后台 REST API
- `knowsphere-rag/`：Python RAG Engine（第一阶段工程设计已确认，待实施）

`knowsphere-rag` 保持独立构建、镜像、数据库迁移和部署边界，负责文档解析、切片、Embedding、向量检索、Rerank、Prompt 构建、LLM 调用和引用生成。后续 Go 后台通过内部 API 对接，而不参与 RAG Pipeline 的执行。

## 能力状态

### 已有基础能力（当前仓库）

- 认证与会话（JWT）
- RBAC：用户、角色、菜单、部门
- 字典、系统配置
- 文件管理（本地存储）
- 审计日志与登录日志
- 统一响应、错误码、分页、Swagger 文档
- Prometheus 指标、健康检查

### 正在建设能力

- 工作空间 / 租户模型
- 智能应用管理
- 知识库与文档生命周期管理
- Prompt 配置、RAG 策略、模型配置
- 会话与消息、检索调试、用户反馈

### 规划能力

- Python RAG Engine（`knowsphere-rag`，第一阶段工程设计已确认，待实施）
- PostgreSQL + pgvector 向量检索
- Embedding / Reranker / LLM 模型服务

## 目录结构

```
├── react-admin/   # 前端（React 管理与使用界面）
├── base-go-api/   # 后端（Go 平台后台 REST API）
├── knowsphere-rag/ # Python RAG 执行服务（待实施）
├── docs/
│   ├── adr/       # 架构决策记录
│   └── agents/    # Agent skills 仓库级配置
├── CONTEXT.md     # 领域术语与架构上下文
└── CLAUDE.md      # Agent 开发约定
```

## 技术栈

**前端 `react-admin/`**
React 19 · TypeScript · Vite 6 · Tailwind CSS · shadcn/ui · react-router-dom v7 · Zustand · react-hook-form + zod

**后端 `base-go-api/`**
Go 1.26 · Gin · GORM · PostgreSQL · Goose migration · Koanf 配置 · JWT 认证 · Prometheus · Swagger

## 快速开始

### 本地运行

本地跨服务编排只使用根目录的 `deploy/` 与 `Makefile`，详见 [deploy/README.md](deploy/README.md)。首次使用：

```zsh
make init-env
# 编辑 deploy/.env.local，至少替换 POSTGRES_PASSWORD
make dev-deps       # 仅 PostgreSQL + pgvector，不执行 migration
make migrate        # 显式执行 Go 与 RAG migration
make stack          # 已迁移的 Go API :18080 + RAG API :18100，等待健康
```

Swagger：<http://127.0.0.1:18080/swagger/index.html>；健康检查：`/health`，数据库就绪检查：`/ready`。原生 Go/Python 进程仍用于断点调试，但与 Compose 使用同一份 `deploy/.env.local` 派生配置。

### 前端

```zsh
make web   # http://127.0.0.1:15173
```

前端开发请求保持相对路径 `/api`，由 Vite 代理到运行在 `18080` 的 Go API；不在前端本机配置中写死 API 地址。

## 文档

- 后端启动与调试细节：[base-go-api/README.md](base-go-api/README.md)
- 本地 PostgreSQL 17 + pgvector：[docs/pgvector-local-development.md](docs/pgvector-local-development.md)
- 领域术语与架构约定：[CONTEXT.md](CONTEXT.md)
- 架构决策：[docs/adr/](docs/adr/)
- RAG Engine V0.1 架构：[ADR-0007](docs/adr/0007-rag-engine-v01-architecture.md)
- 品牌与底层标识迁移计划：[docs/rename-plan.md](docs/rename-plan.md)
