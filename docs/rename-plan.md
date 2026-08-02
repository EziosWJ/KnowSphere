# 知域 KnowSphere —— 品牌迁移计划（rename-plan）

本文件记录从脚手架旧标识向"知域 KnowSphere"迁移时，**因兼容性风险暂未直接替换**的底层名称，以及后续迁移的建议步骤。

## 状态说明

本次品牌调整已完成用户可见名称与文档层的统一（前端 UI、README、CONTEXT.md、CLAUDE.md、Swagger 标题、服务描述等）。以下底层标识因可能影响构建、运行、数据或既有契约，**本次保留**，需要单独评估后迁移。

---

## 1. Go Module Path

**旧值**：`github.com/EziosWJ/base-project-golang/base-go-api`

- **影响范围**：所有 Go 源码的 import 路径（约 60+ 处），包括 `cmd/`、`internal/`、`integration/`、`docs.go`。
- **风险**：一次性全局替换后，需同步 `go.mod` 并验证 `go build ./...`、`go test ./...` 与集成测试；属于机械但影响面大的改动。
- **建议步骤**：
  1. 修改 `go.mod` 中 `module` 行为 `github.com/EziosWJ/knowsphere/base-go-api`（或目标路径）。
  2. 全仓库 `sed` 替换 `github.com/EziosWJ/base-project-golang` → 新路径。
  3. 执行 `go mod tidy`、`go build ./...`、`go test ./...`。
  4. 提交后不影响运行时行为，仅影响源码导入路径与构建缓存。

## 2. 数据库名（PostgreSQL database / user）

**旧值**：`base_go_api`

- **出现位置**：`configs/config.dev.example.yaml`、`configs/config.prod.example.yaml`、`.env`、`.env.example`、`docker-compose.dev.yml`、`internal/config/load_test.go`、`internal/platform/database/database_test.go`。
- **风险**：数据库名是运行时基础设施，改它需要迁移/重建现有数据库，且所有开发机与部署环境的连接串都要同步修改。**不属于展示层**。
- **建议步骤**：仅在需要正式切换数据库命名时执行：
  1. 规划停机窗口，导出旧库。
  2. 新建 `knowsphere`（或 `knowsphere_api`）数据库与用户，导入数据。
  3. 同步修改上述配置与测试断言。
  4. 更新 `.env` 与部署文档。

## 3. 文件存储挂载路径（Docker / 本机）

**旧值**：`/var/lib/base-go-api/uploads`

- **出现位置**：`internal/config/load.go`（`file.storage_root` 默认值）、`docker-compose.dev.yml`（volume 挂载）、`.env.example`、`.env`、`Dockerfile`（`mkdir -p`）。
- **风险**：路径同时被 Go 配置默认值、Docker 挂载点、Dockerfile 声明和已有上传数据引用。修改后，已有上传文件需迁移到新路径，否则历史文件丢失。
- **建议步骤**：作为配置值通过 `APP_FILE__STORAGE_ROOT` 覆盖即可，不必改代码默认值；如确需统一命名，迁移 volume 中数据后同步修改四处。

## 4. Docker Compose 命名卷名

**旧值**：`base_go_api_postgres_data`、`base_go_api_uploads`

- **出现位置**：`docker-compose.dev.yml`（volumes 声明与挂载）。
- **风险**：volume 名改动后，旧 volume 成为孤儿卷，本机开发数据需要重建或显式 `docker volume` 迁移。
- **建议步骤**：低优先级；`docker volume create` + 数据迁移或直接重建开发库。

## 5. JWT Issuer / Audience（已改默认值，注意既有 token）

**旧值**：issuer `base-go-api`，audience `react-admin`
**新值**：issuer `knowsphere-api`，audience `knowsphere-web`（本次已改）

- **注意**：JWT 默认值已更新，但**改默认值会使已签发的 token 失效**。开发环境通常可接受（重新登录即可）；若存在已部署环境，需在部署时同步更新前端与后端的签发/校验配置，保证一致。

## 6. Git 仓库地址

- 原 remote 为 `git@github.com:EziosWJ/base-project-golang.git`，已迁移至 `git@github.com:EziosWJ/KnowSphere.git`。
- 仓库改名不影响代码运行，但影响 clone 地址、CI 触发器与文档中的链接。

## 7. 其他测试内旧标识

- `integration/postgres_integration_test.go` 中临时容器名 `base-go-api-integration-%d` 已改为 `knowsphere-integration-%d`（本次已改）。
- 数据库 URL 测试断言中的 `base_go_api` 随数据库名项一并迁移。

---

## 结论

本次修改未破坏以下工程兼容性：

- Go Module Path（保留）
- 数据库名称与连接串（保留）
- 文件存储挂载路径（保留，支持配置覆盖）
- Docker Compose volume 名（保留）
- API 路径、配置项 Key、环境变量名（均未改）

后续如需迁移，按上述"建议步骤"逐项执行，每次迁移后运行 `go build ./...`、`go test ./...` 与前端构建验证。
