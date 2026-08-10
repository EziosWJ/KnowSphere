# 知域 KnowSphere 平台后台（base-go-api）本地开发与调试

`base-go-api` 是知域 KnowSphere 的 Go 平台后台（REST API），基于 Go、Gin、GORM 和 PostgreSQL，承载认证、RBAC、部门、用户、字典、系统配置、文件与日志等平台能力。数据库结构与内置数据由独立的 Goose migration 管理；API 启动时不会执行 migration 或 GORM `AutoMigrate()`。

## 前置条件

- Go 1.26（与 `go.mod` 保持一致）
- Docker 与 Docker Compose（运行本地 PostgreSQL、Docker Compose 开发模式及集成测试）
- 使用 VS Code 调试时，安装官方 Go 扩展

本地数据库使用 PostgreSQL 17 + pgvector。数据库容器、扩展初始化、已有数据卷处理和
连接参数详见 [项目 pgvector 开发文档](../docs/pgvector-local-development.md)。跨服务 Compose
只由根目录 `deploy/` 管理，不能再使用本目录的 Compose 文件。

## 配置说明

应用按以下顺序加载配置，后者覆盖前者：

```text
默认值
→ configs/config.yaml
→ configs/config.{APP_ENV}.yaml
→ APP_ 环境变量
```

`APP_ENV` 只能通过进程环境变量指定，支持 `dev`、`test`、`prod`，未设置时默认为 `dev`。服务会按需读取同名环境 YAML；统一本地工作流不创建环境 YAML，而由派生环境变量覆盖本机连接参数。

实际环境 YAML 一律不提交 Git：

- `configs/config.yaml`：基础配置，不含环境特定凭据；
- `configs/config.dev.example.yaml`、`configs/config.prod.example.yaml`：历史环境模板，值为占位符，随仓库提交；
- 实际环境 YAML 仅用于非统一工作流；不得作为本地日常运行的第二份配置来源。

本地 Go、RAG、容器和 VS Code 调试的唯一可编辑配置是仓库根目录 `deploy/.env.local`。执行 `make sync-env` 后，派生的 `deploy/.runtime/native.env` 会注入正确的数据库地址、JWT 与端口；不要为日常开发再创建 `configs/config.dev.yaml` 或服务级 `.env`。

## 容器验收栈

在仓库根目录首次执行 `make init-env` 并填写 `deploy/.env.local` 后：

```zsh
make dev-deps   # 仅启动数据库，不改写 Schema
make migrate    # 显式执行 Go 与 RAG migration
make stack      # 后台启动验收栈并等待 Go/RAG 的 /ready
```

`make migrate` 是唯一执行 Go 与 RAG migration 的命令；首次初始化或更新 migration 后必须在启动前显式运行。`make stack` 的依赖顺序仅为 `postgres` → Go/RAG API，不会执行 migration。Go API 地址为 <http://127.0.0.1:18080>，Swagger 为 <http://127.0.0.1:18080/swagger/index.html>。`make dev-down` 只停止容器、不删除数据卷；日志用 `make logs SERVICE=api` 查看。

## 方式二：VS Code 断点调试

此方式只用 Docker 运行 PostgreSQL，API 与 migration 由本机 Go 调试器启动。请勿同时运行 Compose 的 `api` 服务，否则会占用本机 `18080` 端口。

### 1. 准备配置和数据库

首次调试前，先在仓库根目录创建统一环境并启动数据库：

```zsh
cd ..
make init-env
# 编辑 deploy/.env.local：替换数据库密码
make dev-deps
make sync-env
```

派生的 `deploy/.runtime/native.env` 提供原生运行所需的数据库与 JWT 参数；它由 `make sync-env` 生成，不能手工编辑。

### 2. 在 VS Code 执行 migration

仓库根目录的 [`.vscode/launch.json`](../.vscode/launch.json) 已提供以下调试配置：

- `Go Migration (dev)`：在同步派生环境后执行 migration；
- `Go API (dev)`：在同步派生环境后启动 API。

在“运行和调试”面板先选择 `Go Migration (dev)` 并按 `F5`。该任务是一次性执行，成功后会自动结束；新增或修改 migration 后也应重新执行一次。

### 3. 启动并调试 API

选择 `Go API (dev)` 并按 `F5`，即可在 Go 代码中设置断点。启动成功后使用上述 `/health`、`/ready` 或 Swagger 地址验证服务。

不使用 VS Code 时，在仓库根目录执行：

```zsh
make migrate
make api
```

## 测试

运行普通单元测试：

```zsh
cd base-go-api
GOCACHE=/tmp/base-go-api-build go test ./...
```

运行 PostgreSQL 集成测试。测试会启动随机名称和随机本机端口的临时 PostgreSQL 容器，不读取工作区开发数据库配置：

```zsh
cd base-go-api
GOCACHE=/tmp/base-go-api-build go test -tags=integration ./integration
```

集成测试需要 Docker daemon 可用，会执行 migration 并检查 Goose 版本表。
