"""PostgreSQL 中 rag 知识库数据的持久化。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from knowsphere_rag.application.knowledge_bases import (
    KnowledgeBaseConflictError,
    KnowledgeBaseNotEmptyError,
)
from knowsphere_rag.bootstrap.config import DatabaseSettings
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference


class PostgresKnowledgeBaseRepository:
    def __init__(self, database: DatabaseSettings) -> None:
        self._database = database

    async def profile_is_enabled(self, profile: RagProfileReference) -> bool:
        async with self._connection() as connection:
            return bool(
                await connection.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM rag.rag_profile
                        WHERE profile_id = $1 AND version = $2 AND status = 'enabled'
                    )
                    """,
                    profile.profile_id,
                    profile.version,
                )
            )

    async def create(self, knowledge_base: KnowledgeBase) -> KnowledgeBase:
        try:
            async with self._connection() as connection:
                async with connection.transaction():
                    await connection.execute(
                    """
                    INSERT INTO rag.knowledge_base (
                        knowledge_base_id, name, description, status,
                        default_rag_profile_id, default_rag_profile_version, active_index_version
                    ) VALUES ($1, $2, $3, $4, $5, $6, 1)
                    """,
                    knowledge_base.knowledge_base_id,
                    knowledge_base.name,
                    knowledge_base.description,
                    knowledge_base.status,
                    knowledge_base.default_rag_profile.profile_id,
                    knowledge_base.default_rag_profile.version,
                )
                    await connection.execute(
                        """
                        INSERT INTO rag.knowledge_base_index_version (
                            knowledge_base_id, version, rag_profile_id, rag_profile_version,
                            embedding_model_alias, embedding_dimension, status, activated_at
                        )
                        SELECT $1, 1, profile_id, version,
                               COALESCE(index_config->>'embedding_model_alias', 'default'),
                               NULLIF(index_config->>'embedding_dimension', '')::integer,
                               'active', CURRENT_TIMESTAMP
                        FROM rag.rag_profile
                        WHERE profile_id = $2 AND version = $3
                        """,
                        knowledge_base.knowledge_base_id,
                        knowledge_base.default_rag_profile.profile_id,
                        knowledge_base.default_rag_profile.version,
                    )
                    row = await connection.fetchrow(
                        """
                        SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                               kb.default_rag_profile_id, kb.default_rag_profile_version,
                               kb.created_at, kb.updated_at, kb.active_index_version,
                               index_version.embedding_model_alias, index_version.embedding_dimension
                        FROM rag.knowledge_base kb
                        JOIN rag.knowledge_base_index_version index_version
                          ON index_version.knowledge_base_id = kb.knowledge_base_id
                         AND index_version.version = kb.active_index_version
                        WHERE kb.knowledge_base_id = $1
                        """,
                        knowledge_base.knowledge_base_id,
                    )
        except asyncpg.UniqueViolationError as exc:
            raise KnowledgeBaseConflictError from exc
        return _to_knowledge_base(row)

    async def register(self, knowledge_base: KnowledgeBase) -> tuple[KnowledgeBase, bool]:
        try:
            async with self._connection() as connection:
                async with connection.transaction():
                    existing = await connection.fetchrow(
                        """
                        SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                               kb.default_rag_profile_id, kb.default_rag_profile_version,
                               kb.created_at, kb.updated_at, kb.active_index_version,
                               index_version.embedding_model_alias,
                               index_version.embedding_dimension
                        FROM rag.knowledge_base kb
                        JOIN rag.knowledge_base_index_version index_version
                          ON index_version.knowledge_base_id = kb.knowledge_base_id
                         AND index_version.version = kb.active_index_version
                        WHERE kb.knowledge_base_id = $1
                        FOR UPDATE
                        """,
                        knowledge_base.knowledge_base_id,
                    )
                    if existing:
                        if not _same_registration(existing, knowledge_base):
                            raise KnowledgeBaseConflictError
                        return _to_knowledge_base(existing), False

                    await connection.execute(
                        """
                        INSERT INTO rag.knowledge_base (
                            knowledge_base_id, name, description, status,
                            default_rag_profile_id, default_rag_profile_version, active_index_version
                        ) VALUES ($1, $2, $3, $4, $5, $6, 1)
                        """,
                        knowledge_base.knowledge_base_id,
                        knowledge_base.name,
                        knowledge_base.description,
                        knowledge_base.status,
                        knowledge_base.default_rag_profile.profile_id,
                        knowledge_base.default_rag_profile.version,
                    )
                    await connection.execute(
                        """
                        INSERT INTO rag.knowledge_base_index_version (
                            knowledge_base_id, version, rag_profile_id, rag_profile_version,
                            embedding_model_alias, embedding_dimension, status, activated_at
                        )
                        SELECT $1, 1, profile_id, version,
                               COALESCE(index_config->>'embedding_model_alias', 'default'),
                               NULLIF(index_config->>'embedding_dimension', '')::integer,
                               'active', CURRENT_TIMESTAMP
                        FROM rag.rag_profile
                        WHERE profile_id = $2 AND version = $3
                        """,
                        knowledge_base.knowledge_base_id,
                        knowledge_base.default_rag_profile.profile_id,
                        knowledge_base.default_rag_profile.version,
                    )
                    row = await connection.fetchrow(
                        """
                        SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                               kb.default_rag_profile_id, kb.default_rag_profile_version,
                               kb.created_at, kb.updated_at, kb.active_index_version,
                               index_version.embedding_model_alias,
                               index_version.embedding_dimension
                        FROM rag.knowledge_base kb
                        JOIN rag.knowledge_base_index_version index_version
                          ON index_version.knowledge_base_id = kb.knowledge_base_id
                         AND index_version.version = kb.active_index_version
                        WHERE kb.knowledge_base_id = $1
                        """,
                        knowledge_base.knowledge_base_id,
                    )
        except asyncpg.UniqueViolationError as exc:
            raise KnowledgeBaseConflictError from exc
        return _to_knowledge_base(row), True

    async def update(self, knowledge_base: KnowledgeBase) -> KnowledgeBase:
        try:
            async with self._connection() as connection:
                async with connection.transaction():
                    await connection.execute(
                        """
                        UPDATE rag.knowledge_base
                        SET name = $2,
                            description = $3,
                            default_rag_profile_id = $4,
                            default_rag_profile_version = $5,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE knowledge_base_id = $1
                        """,
                        knowledge_base.knowledge_base_id,
                        knowledge_base.name,
                        knowledge_base.description,
                        knowledge_base.default_rag_profile.profile_id,
                        knowledge_base.default_rag_profile.version,
                    )
                    await connection.execute(
                        """
                        UPDATE rag.knowledge_base_index_version index_version
                        SET rag_profile_id = $2,
                            rag_profile_version = $3,
                            embedding_model_alias = COALESCE(profile.index_config->>'embedding_model_alias', 'default'),
                            embedding_dimension = NULLIF(profile.index_config->>'embedding_dimension', '')::integer
                        FROM rag.rag_profile profile, rag.knowledge_base kb
                        WHERE index_version.knowledge_base_id = $1
                          AND kb.knowledge_base_id = index_version.knowledge_base_id
                          AND index_version.version = kb.active_index_version
                          AND profile.profile_id = $2
                          AND profile.version = $3
                        """,
                        knowledge_base.knowledge_base_id,
                        knowledge_base.default_rag_profile.profile_id,
                        knowledge_base.default_rag_profile.version,
                    )
                    row = await connection.fetchrow(
                        """
                        SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                               kb.default_rag_profile_id, kb.default_rag_profile_version,
                               kb.created_at, kb.updated_at, kb.active_index_version,
                               index_version.embedding_model_alias,
                               index_version.embedding_dimension
                        FROM rag.knowledge_base kb
                        JOIN rag.knowledge_base_index_version index_version
                          ON index_version.knowledge_base_id = kb.knowledge_base_id
                         AND index_version.version = kb.active_index_version
                        WHERE kb.knowledge_base_id = $1
                        """,
                        knowledge_base.knowledge_base_id,
                    )
        except asyncpg.UniqueViolationError as exc:
            raise KnowledgeBaseConflictError from exc
        if row is None:
            raise KeyError(knowledge_base.knowledge_base_id)
        return _to_knowledge_base(row)

    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None:
        async with self._connection() as connection:
            row = await connection.fetchrow(
                """
                SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                       kb.default_rag_profile_id, kb.default_rag_profile_version,
                       kb.created_at, kb.updated_at, kb.active_index_version,
                       index_version.embedding_model_alias, index_version.embedding_dimension
                FROM rag.knowledge_base kb
                JOIN rag.knowledge_base_index_version index_version
                  ON index_version.knowledge_base_id = kb.knowledge_base_id
                 AND index_version.version = kb.active_index_version
                WHERE kb.knowledge_base_id = $1
                """,
                knowledge_base_id,
            )
        return _to_knowledge_base(row) if row else None

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]:
        async with self._connection() as connection:
            rows = await connection.fetch(
                """
                SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                       kb.default_rag_profile_id, kb.default_rag_profile_version,
                       kb.created_at, kb.updated_at, kb.active_index_version,
                       index_version.embedding_model_alias, index_version.embedding_dimension
                FROM rag.knowledge_base kb
                JOIN rag.knowledge_base_index_version index_version
                  ON index_version.knowledge_base_id = kb.knowledge_base_id
                 AND index_version.version = kb.active_index_version
                ORDER BY kb.created_at DESC, kb.knowledge_base_id DESC
                LIMIT $1 OFFSET $2
                """,
                limit,
                offset,
            )
        return [_to_knowledge_base(row) for row in rows]

    async def delete(self, knowledge_base_id: str) -> KnowledgeBase | None:
        """Delete an empty execution projection without relying on cascades."""
        async with self._connection() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT kb.knowledge_base_id, kb.name, kb.description, kb.status,
                           kb.default_rag_profile_id, kb.default_rag_profile_version,
                           kb.created_at, kb.updated_at, kb.active_index_version,
                           index_version.embedding_model_alias,
                           index_version.embedding_dimension
                    FROM rag.knowledge_base kb
                    JOIN rag.knowledge_base_index_version index_version
                      ON index_version.knowledge_base_id = kb.knowledge_base_id
                     AND index_version.version = kb.active_index_version
                    WHERE kb.knowledge_base_id = $1
                    FOR UPDATE OF kb
                    """,
                    knowledge_base_id,
                )
                if row is None:
                    return None
                has_documents = await connection.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM rag.document WHERE knowledge_base_id = $1)",
                    knowledge_base_id,
                )
                if has_documents:
                    raise KnowledgeBaseNotEmptyError
                await connection.execute(
                    "DELETE FROM rag.knowledge_base_index_version WHERE knowledge_base_id = $1",
                    knowledge_base_id,
                )
                await connection.execute(
                    "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1",
                    knowledge_base_id,
                )
        return _to_knowledge_base(row)

    @asynccontextmanager
    async def _connection(self):
        connection = await asyncpg.connect(
            self._database.asyncpg_url(),
            timeout=self._database.connect_timeout_seconds,
        )
        try:
            yield connection
        finally:
            await connection.close()


def _to_knowledge_base(row: Any) -> KnowledgeBase:
    return KnowledgeBase(
        knowledge_base_id=row["knowledge_base_id"],
        name=row["name"],
        description=row["description"],
        status=row["status"],
        default_rag_profile=RagProfileReference(
            profile_id=row["default_rag_profile_id"],
            version=row["default_rag_profile_version"],
        ),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        active_index_version=row.get("active_index_version", 1),
        embedding_model_alias=row.get("embedding_model_alias", "default"),
        embedding_dimension=row.get("embedding_dimension"),
    )


def _same_registration(row: Any, knowledge_base: KnowledgeBase) -> bool:
    return (
        row["name"] == knowledge_base.name
        and row["description"] == knowledge_base.description
        and row["status"] == knowledge_base.status
        and row["default_rag_profile_id"] == knowledge_base.default_rag_profile.profile_id
        and row["default_rag_profile_version"] == knowledge_base.default_rag_profile.version
    )
