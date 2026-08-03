# 本地 pgvector 开发数据库

本项目的本地开发数据库使用 `pgvector/pgvector:pg17`，在 PostgreSQL 17
中提供 `vector` 扩展。数据库由 `base-go-api/docker-compose.dev.yml` 管理，
宿主机只暴露本地地址 `127.0.0.1:54329`。

## 首次使用

前置条件：已安装并启动 Docker Desktop 或 Docker Engine，并准备好
`base-go-api/.env`。如果尚未创建配置：

```zsh
cd base-go-api
cp .env.example .env
# 编辑 .env，至少修改 POSTGRES_PASSWORD 和 APP_JWT__SECRET
```

只启动数据库：

```zsh
docker compose -f docker-compose.dev.yml up -d --wait postgres
```

初始化 SQL 会在数据库目录首次创建时自动执行，启用 `vector` 扩展。验证：

```zsh
docker compose -f docker-compose.dev.yml exec -T postgres \
  sh -lc 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "SELECT extname, extversion FROM pg_extension WHERE extname = '\''vector'\'';"'
```

预期结果中应包含 `vector` 及其版本号。

## 已有数据库卷

如果 `base_go_api_postgres_data` 是在切换到 pgvector 镜像前创建的，
Docker 不会再次执行 `/docker-entrypoint-initdb.d` 下的初始化脚本。启动新镜像后，
手动执行一次即可，不会删除已有数据：

```zsh
docker compose -f docker-compose.dev.yml exec -T postgres \
  sh -lc 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "CREATE EXTENSION IF NOT EXISTS vector;"'
```

## 运行 Go 后端

同时启动数据库、migration 和 API：

```zsh
docker compose -f docker-compose.dev.yml up --build
```

本机直接运行 Go API 时，连接配置为：

```yaml
database:
  url: postgres://127.0.0.1:54329/base_go_api?sslmode=disable
  username: base_go_api
  password: your-local-password
```

如果在 Compose 的其他容器中连接数据库，主机名使用 `postgres`，端口使用
容器端口 `5432`，不要使用宿主机映射端口 `54329`。

## 停止、保留和重置

停止容器但保留数据库数据：

```zsh
docker compose -f docker-compose.dev.yml down
```

仅在确认不需要本地数据时，删除数据库卷并重新初始化：

```zsh
docker compose -f docker-compose.dev.yml down
docker volume rm base_go_api_postgres_data
docker compose -f docker-compose.dev.yml up -d --wait postgres
```

删除数据库卷是破坏性操作；它会清除本机开发数据库中的表、账号和向量数据。
