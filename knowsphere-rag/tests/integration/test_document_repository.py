"""持久化索引任务领取的集成验证。"""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg

from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository


async def test_claim_next_job_maps_running_job_status() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = KnowledgeBase(
        knowledge_base_id=knowledge_base_id,
        name=f"文档仓储集成测试-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=profile,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    knowledge_bases = PostgresKnowledgeBaseRepository(settings.database)

    try:
        await knowledge_bases.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, metadata
                ) VALUES ($1, $2, 'fixture.txt', 'text/plain', repeat('a', 64), '/tmp/fixture.txt',
                          $3, $4, 'queued', '{}'::jsonb)
                """,
                document_id,
                knowledge_base_id,
                profile.profile_id,
                profile.version,
            )
            await connection.execute(
                """
                INSERT INTO rag.document_index_version (
                    document_id, version, rag_profile_id, rag_profile_version, content_hash, status,
                    knowledge_base_index_version
                ) VALUES ($1, 1, $2, $3, repeat('a', 64), 'queued', 1)
                """,
                document_id,
                profile.profile_id,
                profile.version,
            )
            await connection.execute(
                """
                INSERT INTO rag.index_job (job_id, document_id, document_index_version, status)
                VALUES ($1, $2, 1, 'queued')
                """,
                job_id,
                document_id,
            )
        finally:
            await connection.close()

        claimed = await PostgresDocumentRepository(settings.database).claim_next_job()

        assert claimed is not None
        assert claimed.job.job_id == job_id
        assert claimed.job.status == "running"
        assert claimed.document.document_id == document_id
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            states = await connection.fetchrow(
                """
                SELECT job.status AS job_status, index_version.status AS index_status
                FROM rag.index_job job
                JOIN rag.document_index_version index_version
                  ON index_version.document_id = job.document_id
                 AND index_version.version = job.document_index_version
                WHERE job.job_id = $1
                """,
                job_id,
            )
        finally:
            await connection.close()
        assert states["job_status"] == "running"
        assert states["index_status"] == "indexing"
    finally:
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", knowledge_base_id
            )
        finally:
            await connection.close()
