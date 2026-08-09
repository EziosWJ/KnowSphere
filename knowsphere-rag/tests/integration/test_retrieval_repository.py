"""针对本地 pgvector 的活动索引与 Metadata 过滤验证。"""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg
import pytest

from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository
from knowsphere_rag.infrastructure.retrieval_repository import PostgresRetrievalRepository


async def test_retrieval_repository_filters_active_knowledge_base_index_and_metadata() -> None:
    settings = load_settings()
    kb_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    chunk_id = new_prefixed_ulid("chunk_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = KnowledgeBase(
        knowledge_base_id=kb_id,
        name=f"检索仓储集成测试-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=profile,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    kb_repository = PostgresKnowledgeBaseRepository(settings.database)
    try:
        await kb_repository.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            vector = "[1," + ",".join("0" for _ in range(1023)) + "]"
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, active_index_version, metadata
                ) VALUES ($1, $2, 'fixture.txt', 'text/plain', repeat('a', 64), '/tmp/fixture.txt',
                          $3, $4, 'indexed', 1, '{"city":"A"}'::jsonb)
                """,
                document_id, kb_id, profile.profile_id, profile.version,
            )
            await connection.execute(
                """
                INSERT INTO rag.document_index_version (
                    document_id, version, rag_profile_id, rag_profile_version, content_hash, status,
                    chunk_count, knowledge_base_index_version
                ) VALUES ($1, 1, $2, $3, repeat('a', 64), 'indexed', 1, 1)
                """,
                document_id, profile.profile_id, profile.version,
            )
            await connection.execute(
                """
                INSERT INTO rag.chunk (
                    chunk_id, document_id, document_index_version, ordinal, content, metadata, embedding
                ) VALUES ($1, $2, 1, 0, '仅用于集成测试的内容', '{"city":"A"}'::jsonb, $3::vector)
                """,
                chunk_id, document_id, vector,
            )
        finally:
            await connection.close()

        repository = PostgresRetrievalRepository(settings.database)
        indexes = await repository.active_indexes([kb_id])
        results = await repository.search(
            indexes=indexes,
            query_vector=[1.0] + [0.0] * 1023,
            metadata_filter={"city": "A"},
            limit=5,
        )
        excluded = await repository.search(
            indexes=indexes,
            query_vector=[1.0] + [0.0] * 1023,
            metadata_filter={"city": "B"},
            limit=5,
        )
        assert [item.chunk_id for item in results] == [chunk_id]
        assert excluded == []
    finally:
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute("DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", kb_id)
        finally:
            await connection.close()
