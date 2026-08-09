"""PostgreSQL 中 rag 知识库数据的持久化。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from knowsphere_rag.application.knowledge_bases import KnowledgeBaseConflictError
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
