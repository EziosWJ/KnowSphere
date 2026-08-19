"""持久化文档提交与索引任务领取的集成验证。"""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
import pytest

from knowsphere_rag.application.documents import DocumentConflictError, DocumentService
from knowsphere_rag.bootstrap.config import load_settings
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


async def test_claim_next_job_maps_running_job_status() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = _knowledge_base(knowledge_base_id, profile, "文档仓储集成测试")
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

        claimed = await PostgresDocumentRepository(settings.database).claim_next_job(
            worker_id="integration-worker", lease_seconds=30, max_attempts=3
        )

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
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_document_and_job_status_queries_follow_queued_running_succeeded_failed() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = _knowledge_base(knowledge_base_id, profile, "文档状态查询集成测试")
    knowledge_bases = PostgresKnowledgeBaseRepository(settings.database)
    repository = PostgresDocumentRepository(settings.database)

    try:
        await knowledge_bases.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, metadata
                ) VALUES ($1, $2, 'fixture.txt', 'text/plain', repeat('b', 64), '/tmp/status-fixture.txt',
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
                    knowledge_base_index_version, chunk_count
                ) VALUES ($1, 1, $2, $3, repeat('b', 64), 'queued', 1, NULL)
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

        queued = await repository.get_document_status(knowledge_base_id, document_id)
        assert queued is not None
        assert queued.status == "queued"
        assert queued.index_job.status == "queued"
        assert queued.index_job.attempts == 0

        claimed = await repository.claim_next_job(
            worker_id="integration-worker", lease_seconds=30, max_attempts=3
        )
        assert claimed is not None
        assert claimed.job.job_id == job_id
        running = await repository.get_index_job_status(job_id)
        assert running is not None
        assert running.status == "indexing"
        assert running.index_job.status == "running"
        assert running.index_job.attempts == 1

        await repository.complete_job(claimed, chunk_count=4)
        succeeded = await repository.get_document_status(knowledge_base_id, document_id)
        assert succeeded is not None
        assert succeeded.status == "indexed"
        assert succeeded.active_index_version == 1
        assert succeeded.active_chunk_count == 4
        assert succeeded.index_version.chunk_count == 4
        assert succeeded.index_job.status == "succeeded"

        document = await repository.get_document(knowledge_base_id, document_id)
        assert document is not None
        reindex = await repository.create_reindex(document)
        failed_job_id = reindex.job.job_id
        failed_claim = await repository.claim_next_job(
            worker_id="integration-worker", lease_seconds=30, max_attempts=3
        )
        assert failed_claim is not None
        assert failed_claim.job.job_id == failed_job_id
        await repository.fail_job(failed_claim, "DOCUMENT_PARSE_FAILED")

        failed = await repository.get_index_job_status(failed_job_id)
        assert failed is not None
        assert failed.status == "indexed"
        assert failed.active_index_version == 1
        assert failed.active_chunk_count == 4
        assert failed.index_version.version == 2
        assert failed.index_job.status == "failed"
        assert failed.index_job.error_code == "DOCUMENT_PARSE_FAILED"
        assert failed.index_job.error_stage == "worker"
        assert failed.index_job.error_message == "文档解析失败"
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_stale_job_completion_cannot_roll_back_newer_active_index_version() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    first_job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = _knowledge_base(knowledge_base_id, profile, "旧任务完成防回退测试")
    knowledge_bases = PostgresKnowledgeBaseRepository(settings.database)
    repository = PostgresDocumentRepository(settings.database)

    try:
        await knowledge_bases.create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                INSERT INTO rag.document (
                    document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                    rag_profile_id, rag_profile_version, status, metadata
                ) VALUES ($1, $2, 'fixture.txt', 'text/plain', repeat('c', 64), '/tmp/stale.txt',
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
                ) VALUES ($1, 1, $2, $3, repeat('c', 64), 'queued', 1)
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
                first_job_id,
                document_id,
            )
        finally:
            await connection.close()

        first_claim = await repository.claim_next_job(
            worker_id="old-worker", lease_seconds=30, max_attempts=3
        )
        assert first_claim is not None
        assert first_claim.job.job_id == first_job_id

        document = await repository.get_document(knowledge_base_id, document_id)
        assert document is not None
        second = await repository.create_reindex(document)
        second_claim = await repository.claim_next_job(
            worker_id="new-worker", lease_seconds=30, max_attempts=3
        )
        assert second_claim is not None
        assert second_claim.job.job_id == second.job.job_id
        assert await repository.complete_job(second_claim, chunk_count=5) is True
        assert await repository.complete_job(first_claim, chunk_count=3) is True

        status = await repository.get_document_status(knowledge_base_id, document_id)
        assert status is not None
        assert status.active_index_version == 2
        assert status.active_chunk_count == 5
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_upstream_document_identity_is_idempotent_without_cross_id_hash_reuse(
    tmp_path: Path,
) -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    first_document_id = new_prefixed_ulid("doc_")
    second_document_id = new_prefixed_ulid("doc_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = _knowledge_base(knowledge_base_id, profile, "上游文档幂等集成测试")
    knowledge_bases = PostgresKnowledgeBaseRepository(settings.database)
    service = DocumentService(
        PostgresDocumentRepository(settings.database),
        LocalDocumentStorage(tmp_path),
        max_upload_bytes=1024,
    )

    try:
        await knowledge_bases.create(knowledge_base)
        command = {
            "knowledge_base_id": knowledge_base_id,
            "filename": "guide.md",
            "metadata": {"source": "integration"},
        }
        created = await service.submit_stream(
            **command,
            stream=io.BytesIO(b"# same content"),
            idempotency_key="first-command",
            document_id=first_document_id,
        )
        replayed = await service.submit_stream(
            **command,
            stream=io.BytesIO(b"# same content"),
            idempotency_key="first-command",
            document_id=first_document_id,
        )
        assert created.created is True
        assert replayed.created is False
        assert replayed.document.document_id == first_document_id

        with pytest.raises(DocumentConflictError):
            await service.submit_stream(
                **command,
                stream=io.BytesIO(b"# same content"),
                idempotency_key="second-command",
                document_id=second_document_id,
            )

        with pytest.raises(DocumentConflictError):
            await service.submit_stream(
                **command,
                stream=io.BytesIO(b"# changed content"),
                idempotency_key="first-command",
                document_id=first_document_id,
            )

        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            counts = await connection.fetchrow(
                """
                SELECT
                    (SELECT count(*) FROM rag.document WHERE knowledge_base_id = $1) AS documents,
                    (SELECT count(*) FROM rag.document_index_version iv
                       JOIN rag.document d ON d.document_id = iv.document_id
                      WHERE d.knowledge_base_id = $1) AS versions,
                    (SELECT count(*) FROM rag.index_job job
                       JOIN rag.document d ON d.document_id = job.document_id
                      WHERE d.knowledge_base_id = $1) AS jobs
                """,
                knowledge_base_id,
            )
        finally:
            await connection.close()
        assert dict(counts) == {"documents": 1, "versions": 1, "jobs": 1}
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


def _knowledge_base(
    knowledge_base_id: str,
    profile: RagProfileReference,
    name_prefix: str,
) -> KnowledgeBase:
    now = datetime.now(UTC)
    return KnowledgeBase(
        knowledge_base_id=knowledge_base_id,
        name=f"{name_prefix}-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=profile,
        created_at=now,
        updated_at=now,
    )


async def _delete_knowledge_base(database_url: str, knowledge_base_id: str) -> None:
    connection = await asyncpg.connect(database_url)
    try:
        await connection.execute(
            "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", knowledge_base_id
        )
    finally:
        await connection.close()
