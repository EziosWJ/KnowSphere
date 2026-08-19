"""RAG 删除的 PostgreSQL 事务与重试语义。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest

from knowsphere_rag.application.documents import DocumentService
from knowsphere_rag.application.knowledge_bases import (
    KnowledgeBaseNotEmptyError,
    KnowledgeBaseService,
)
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.documents import Document
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


class _Chunks:
    def __init__(self) -> None:
        self.documents = [SimpleNamespace(id="chunk_delete_1"), SimpleNamespace(id="chunk_delete_2")]

    async def filter_documents_async(self, *, filters):
        return self.documents

    async def delete_documents_async(self, document_ids: list[str]) -> None:
        self.documents = []


async def test_postgres_document_delete_removes_tasks_before_authority_and_retries(
    tmp_path: Path,
) -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    knowledge_base = _knowledge_base(knowledge_base_id, "文档删除集成")
    knowledge_bases = PostgresKnowledgeBaseRepository(settings.database)
    storage_path = tmp_path / document_id / "guide.md"
    storage_path.parent.mkdir()
    storage_path.write_text("delete me", encoding="utf-8")

    try:
        await knowledge_bases.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, metadata, idempotency_key
                ) VALUES ($1, $2, 'guide.md', 'text/markdown', repeat('a', 64), $3,
                          $4, $5, 'queued', '{}'::jsonb, $6)
                """,
                document_id,
                knowledge_base_id,
                str(storage_path),
                PROFILE.profile_id,
                PROFILE.version,
                document_id,
            )
            await connection.execute(
                """
                INSERT INTO rag.document_index_version (
                    document_id, version, rag_profile_id, rag_profile_version,
                    content_hash, status, knowledge_base_index_version
                ) VALUES ($1, 1, $2, $3, repeat('a', 64), 'queued', 1)
                """,
                document_id,
                PROFILE.profile_id,
                PROFILE.version,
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

        chunks = _Chunks()
        service = DocumentService(
            PostgresDocumentRepository(settings.database),
            LocalDocumentStorage(tmp_path),
            max_upload_bytes=1024,
            chunk_store=chunks,
        )
        await service.delete(knowledge_base_id=knowledge_base_id, document_id=document_id)
        await service.delete(knowledge_base_id=knowledge_base_id, document_id=document_id)

        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            counts = await connection.fetchrow(
                """
                SELECT
                    (SELECT count(*) FROM rag.document WHERE document_id = $1) AS documents,
                    (SELECT count(*) FROM rag.document_index_version WHERE document_id = $1) AS versions,
                    (SELECT count(*) FROM rag.index_job WHERE document_id = $1) AS jobs
                """,
                document_id,
            )
        finally:
            await connection.close()
        assert dict(counts) == {"documents": 0, "versions": 0, "jobs": 0}
        assert not storage_path.exists()
        assert chunks.documents == []
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_postgres_knowledge_base_delete_rejects_documents_and_empty_retry_is_idempotent() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    knowledge_base = _knowledge_base(knowledge_base_id, "知识库删除集成")
    repository = PostgresKnowledgeBaseRepository(settings.database)
    try:
        await repository.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, metadata
                ) VALUES ($1, $2, 'guide.md', 'text/markdown', repeat('b', 64), '/tmp/fixture.md',
                          $3, $4, 'queued', '{}'::jsonb)
                """,
                document_id,
                knowledge_base_id,
                PROFILE.profile_id,
                PROFILE.version,
            )
        finally:
            await connection.close()

        service = KnowledgeBaseService(repository)
        with pytest.raises(KnowledgeBaseNotEmptyError):
            await service.delete(knowledge_base_id=knowledge_base_id)

        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute("DELETE FROM rag.document WHERE document_id = $1", document_id)
        finally:
            await connection.close()
        await service.delete(knowledge_base_id=knowledge_base_id)
        await service.delete(knowledge_base_id=knowledge_base_id)
        assert await repository.get(knowledge_base_id) is None
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


def _knowledge_base(knowledge_base_id: str, prefix: str) -> KnowledgeBase:
    now = datetime.now(UTC)
    return KnowledgeBase(
        knowledge_base_id=knowledge_base_id,
        name=f"{prefix}-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=PROFILE,
        created_at=now,
        updated_at=now,
    )


async def _delete_knowledge_base(database_url: str, knowledge_base_id: str) -> None:
    connection = await asyncpg.connect(database_url)
    try:
        await connection.execute("DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", knowledge_base_id)
    finally:
        await connection.close()
