"""RAG 基础服务的只读就绪检查。

`/ready` 只回答服务基础是否可接收请求，不把 Embedding、Chat 或 Reranker
等可选执行能力混入其中。能力状态由 :mod:`application.capabilities` 单独报告。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg

from knowsphere_rag.bootstrap.config import Settings


# 该值必须和当前 RAG Alembic 目录的唯一 head 保持一致。迁移未到 head 时，
# 服务仍可活着，但不能声明基础就绪。
ALEMBIC_HEAD = "20260818_0012"

REQUIRED_TABLES = (
    "rag.rag_profile",
    "rag.knowledge_base",
    "rag.document",
    "rag.document_index_version",
    "rag.index_job",
    "rag.knowledge_base_index_version",
    "rag.retrieval_trace",
    "rag.haystack_documents",
    "rag.worker_heartbeat",
)

REQUIRED_INDEXES = (
    "rag.ix_index_job_pending",
    "rag.ix_index_job_claimable",
    "rag.ix_haystack_documents_keyword",
    "rag.ix_haystack_documents_embedding_hnsw",
)

REQUIRED_SCHEMA_OBJECTS = REQUIRED_TABLES + REQUIRED_INDEXES

ConnectionFactory = Callable[..., Awaitable[Any]]


class ReadinessChecker:
    """检查 PostgreSQL、pgvector、迁移、Schema 对象和内部鉴权配置。"""

    def __init__(
        self,
        settings: Settings,
        *,
        connection_factory: ConnectionFactory | None = None,
    ) -> None:
        self._settings = settings
        self._connection_factory = connection_factory or asyncpg.connect

    async def check(self) -> tuple[bool, dict[str, dict[str, Any]]]:
        checks = await self._check_database()
        checks["internal_api_key"] = self._check_internal_api_key()
        is_ready = all(check["status"] == "ok" for check in checks.values())
        return is_ready, checks

    async def _check_database(self) -> dict[str, dict[str, Any]]:
        try:
            connection = await self._connection_factory(
                self._settings.database.asyncpg_url(),
                timeout=self._settings.database.connect_timeout_seconds,
                command_timeout=self._settings.database.query_timeout_seconds,
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError, ValueError):
            return {
                "database": _failed("DATABASE_UNAVAILABLE", "PostgreSQL 不可用"),
                "pgvector": _failed("PGVECTOR_UNAVAILABLE", "无法检查 pgvector"),
                "migrations": _failed("MIGRATION_UNAVAILABLE", "无法检查数据库迁移"),
                "schema": _failed("SCHEMA_UNAVAILABLE", "无法检查必需 Schema 对象"),
            }

        try:
            return await self._check_connection(connection)
        finally:
            await connection.close()

    async def _check_connection(self, connection: Any) -> dict[str, dict[str, Any]]:
        checks: dict[str, dict[str, Any]] = {}
        try:
            extension_version = await connection.fetchval(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError):
            extension_version = None
            checks["pgvector"] = _failed("PGVECTOR_CHECK_FAILED", "无法检查 pgvector")
        if "pgvector" not in checks:
            if extension_version is None:
                checks["pgvector"] = _failed("PGVECTOR_NOT_INSTALLED", "未安装 pgvector 扩展")
            else:
                checks["pgvector"] = _ok(version=str(extension_version))

        checks["database"] = _ok()
        checks["migrations"] = await self._check_migrations(connection)
        checks["schema"] = await self._check_schema(connection)
        return checks

    async def _check_migrations(self, connection: Any) -> dict[str, Any]:
        try:
            rows = await connection.fetch("SELECT version_num FROM rag.alembic_version")
        except (asyncpg.PostgresError, asyncpg.InterfaceError):
            return _failed("MIGRATION_TABLE_MISSING", "Alembic 版本表不存在")

        versions = [str(row["version_num"]) for row in rows]
        if not versions:
            return _failed("MIGRATION_NOT_APPLIED", "尚未执行 RAG 数据库迁移")
        if versions != [ALEMBIC_HEAD]:
            return _failed("MIGRATION_NOT_AT_HEAD", "RAG 数据库迁移未到当前版本", current=versions)
        return _ok(head=ALEMBIC_HEAD)

    async def _check_schema(self, connection: Any) -> dict[str, Any]:
        missing: list[str] = []
        for object_name in REQUIRED_TABLES:
            schema_name, relation_name = object_name.split(".", 1)
            try:
                exists = await connection.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM pg_class relation
                        JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
                        WHERE namespace.nspname = $1
                          AND relation.relname = $2
                          AND relation.relkind IN ('r', 'p')
                    )
                    """,
                    schema_name,
                    relation_name,
                )
            except (asyncpg.PostgresError, asyncpg.InterfaceError):
                return _failed("SCHEMA_CHECK_FAILED", "无法检查必需 Schema 对象")
            if not exists:
                missing.append(object_name)
        for object_name in REQUIRED_INDEXES:
            schema_name, index_name = object_name.split(".", 1)
            try:
                valid = await connection.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM pg_index index_state
                        JOIN pg_class index_relation ON index_relation.oid = index_state.indexrelid
                        JOIN pg_namespace namespace ON namespace.oid = index_relation.relnamespace
                        WHERE namespace.nspname = $1
                          AND index_relation.relname = $2
                          AND index_relation.relkind = 'i'
                          AND index_state.indisvalid
                          AND index_state.indisready
                    )
                    """,
                    schema_name,
                    index_name,
                )
            except (asyncpg.PostgresError, asyncpg.InterfaceError):
                return _failed("SCHEMA_CHECK_FAILED", "无法检查必需 Schema 对象")
            if not valid:
                missing.append(object_name)
        if missing:
            return _failed("SCHEMA_OBJECT_MISSING", "缺少必需 Schema 对象", missing=missing)
        return _ok(objects=list(REQUIRED_SCHEMA_OBJECTS))

    def _check_internal_api_key(self) -> dict[str, Any]:
        internal_key = self._settings.security.internal_api_key
        if internal_key and internal_key.strip():
            return _ok()
        return _failed("INTERNAL_API_KEY_NOT_CONFIGURED", "RAG 内部 API Key 未配置")


def _ok(**details: Any) -> dict[str, Any]:
    return {"status": "ok", **details}


def _failed(code: str, detail: str, **details: Any) -> dict[str, Any]:
    return {"status": "failed", "code": code, "detail": detail, **details}
