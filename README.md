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

当前仓库承载知域的 **React 前端** 和 **Go 平台后台**：

- `react-admin/`：React 管理与使用界面（SPA）
- `base-go-api/`：Go 平台后台 REST API

**Python RAG Engine 将作为独立服务接入**，负责文档解析、切片、Embedding、向量检索、Rerank、Prompt 构建、LLM 调用和引用生成。本仓库当前不包含 Python 代码，RAG 能力通过独立服务（`knowsphere-rag`）对外提供，本仓库中的 Go 后台通过内部 API 对接。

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

- Python RAG Engine 接入（`knowsphere-rag`）
- PostgreSQL + pgvector 向量检索
- Embedding / Reranker / LLM 模型服务

## 目录结构

```
├── react-admin/   # 前端（React 管理与使用界面）
├── base-go-api/   # 后端（Go 平台后台 REST API）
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

### 后端

两种方式任选其一，详见 [base-go-api/README.md](base-go-api/README.md)。

**方式一：Docker Compose 一键启动**（PostgreSQL + migration + API）

```zsh
cd base-go-api
cp .env.example .env
# 编辑 .env：替换 POSTGRES_PASSWORD 与 APP_JWT__SECRET
docker compose -f docker-compose.dev.yml up --build
```

启动后访问 <http://127.0.0.1:8080>，Swagger 在 <http://127.0.0.1:8080/swagger/index.html>。首次 migration 写入内置管理员 `admin / admin123`（仅本地开发）。

**方式二：本机运行 + VS Code 断点调试**

```zsh
cd base-go-api
cp configs/config.dev.example.yaml configs/config.dev.yaml
# 编辑 configs/config.dev.yaml：替换 database.username/password 与 jwt.secret
docker compose -f docker-compose.dev.yml up -d --wait postgres
APP_ENV=dev go run ./cmd/migrate up --kind all
APP_ENV=dev go run ./cmd/api
```

后端默认监听 `:8099`。测试：`go test ./...`，集成测试 `go test -tags=integration ./integration`（需 Docker）。

### 前端

```zsh
cd react-admin
npm install
npm run dev   # 默认 http://localhost:5173
```

前端通过 `VITE_API_BASE_URL` 指定后端地址（默认同源相对路径）；开发时可在 `.env.local` 中设置为 `http://127.0.0.1:8099`。

## 文档

- 后端启动与调试细节：[base-go-api/README.md](base-go-api/README.md)
- 领域术语与架构约定：[CONTEXT.md](CONTEXT.md)
- 架构决策：[docs/adr/](docs/adr/)
- 品牌与底层标识迁移计划：[docs/rename-plan.md](docs/rename-plan.md)
