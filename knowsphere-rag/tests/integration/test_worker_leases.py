"""索引任务租约的隔离 PostgreSQL 验证。"""

from __future__ import annotations

import asyncio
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


async def test_concurrent_workers_claim_a_queued_job_only_once() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)

    try:
        await PostgresKnowledgeBaseRepository(settings.database).create(
            _knowledge_base(knowledge_base_id, profile)
        )
        await _insert_queued_job(
            settings.database.asyncpg_url(), knowledge_base_id, document_id, job_id, profile
        )

        claimed_a, claimed_b = await asyncio.gather(
            PostgresDocumentRepository(settings.database).claim_next_job(
                worker_id="worker-a", lease_seconds=30, max_attempts=3
            ),
            PostgresDocumentRepository(settings.database).claim_next_job(
                worker_id="worker-b", lease_seconds=30, max_attempts=3
            ),
        )

        claimed = [item for item in (claimed_a, claimed_b) if item is not None]
        assert len(claimed) == 1
        assert claimed[0].job.job_id == job_id
        assert claimed[0].job.attempts == 1
        assert claimed[0].job.last_claimed_by in {"worker-a", "worker-b"}
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_expired_running_job_is_reclaimed_with_same_job_and_version() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)

    try:
        await PostgresKnowledgeBaseRepository(settings.database).create(
            _knowledge_base(knowledge_base_id, profile)
        )
        await _insert_queued_job(
            settings.database.asyncpg_url(), knowledge_base_id, document_id, job_id, profile
        )
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                "UPDATE rag.document SET status = 'indexing' WHERE document_id = $1",
                document_id,
            )
            await connection.execute(
                "UPDATE rag.document_index_version SET status = 'indexing' "
                "WHERE document_id = $1 AND version = 1",
                document_id,
            )
            await connection.execute(
                """
                UPDATE rag.index_job
                SET status = 'running', attempts = 1, started_at = CURRENT_TIMESTAMP,
                    lease_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second',
                    last_claimed_by = 'crashed-worker'
                WHERE job_id = $1
                """,
                job_id,
            )
        finally:
            await connection.close()

        reclaimed = await PostgresDocumentRepository(settings.database).claim_next_job(
            worker_id="worker-b", lease_seconds=30, max_attempts=3
        )

        assert reclaimed is not None
        assert reclaimed.job.job_id == job_id
        assert reclaimed.job.document_index_version == 1
        assert reclaimed.job.attempts == 2
        assert reclaimed.job.last_claimed_by == "worker-b"
        assert reclaimed.job.lease_expires_at is not None
        assert await PostgresDocumentRepository(settings.database).renew_lease(
            reclaimed, worker_id="worker-b", lease_seconds=30
        )
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_expired_job_at_attempt_limit_becomes_safe_terminal_failure() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)

    try:
        await PostgresKnowledgeBaseRepository(settings.database).create(
            _knowledge_base(knowledge_base_id, profile)
        )
        await _insert_queued_job(
            settings.database.asyncpg_url(), knowledge_base_id, document_id, job_id, profile
        )
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                "UPDATE rag.document SET status = 'indexing' WHERE document_id = $1",
                document_id,
            )
            await connection.execute(
                "UPDATE rag.document_index_version SET status = 'indexing' "
                "WHERE document_id = $1 AND version = 1",
                document_id,
            )
            await connection.execute(
                """
                UPDATE rag.index_job
                SET status = 'running', attempts = 3, started_at = CURRENT_TIMESTAMP,
                    lease_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second',
                    last_claimed_by = 'crashed-worker'
                WHERE job_id = $1
                """,
                job_id,
            )
        finally:
            await connection.close()

        repository = PostgresDocumentRepository(settings.database)
        assert await repository.claim_next_job(
            worker_id="worker-b", lease_seconds=30, max_attempts=3
        ) is None

        status = await repository.get_index_job_status(job_id)
        assert status is not None
        assert status.status == "failed"
        assert status.index_version.status == "failed"
        assert status.index_job.status == "failed"
        assert status.index_job.attempts == 3
        assert status.index_job.error_code == "WORKER_LEASE_EXHAUSTED"
        assert status.index_job.error_stage == "worker"
        assert status.index_job.error_message == "索引 Worker 尝试次数已耗尽"
        assert status.index_job.lease_expires_at is None
        assert status.index_job.last_claimed_by == "crashed-worker"
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


async def test_same_worker_reclaim_fences_the_old_claim_from_finalize() -> None:
    settings = load_settings()
    knowledge_base_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    job_id = new_prefixed_ulid("job_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)

    try:
        await PostgresKnowledgeBaseRepository(settings.database).create(
            _knowledge_base(knowledge_base_id, profile)
        )
        await _insert_queued_job(
            settings.database.asyncpg_url(), knowledge_base_id, document_id, job_id, profile
        )
        repository = PostgresDocumentRepository(settings.database)
        first_claim = await repository.claim_next_job(
            worker_id="same-worker", lease_seconds=30, max_attempts=3
        )
        assert first_claim is not None

        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                "UPDATE rag.index_job SET lease_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second' "
                "WHERE job_id = $1",
                job_id,
            )
        finally:
            await connection.close()

        second_claim = await repository.claim_next_job(
            worker_id="same-worker", lease_seconds=30, max_attempts=3
        )
        assert second_claim is not None
        assert first_claim.job.claim_token != second_claim.job.claim_token
        assert await repository.complete_job(first_claim, chunk_count=2) is False
        assert await repository.fail_job(first_claim, "INDEXING_FAILED") is False
        assert await repository.complete_job(second_claim, chunk_count=2) is True
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            published_claim_token = await connection.fetchval(
                "SELECT published_claim_token FROM rag.document_index_version "
                "WHERE document_id = $1 AND version = 1",
                document_id,
            )
        finally:
            await connection.close()
        assert published_claim_token == second_claim.job.claim_token
    finally:
        await _delete_knowledge_base(settings.database.asyncpg_url(), knowledge_base_id)


def _knowledge_base(knowledge_base_id: str, profile: RagProfileReference) -> KnowledgeBase:
    now = datetime.now(UTC)
    return KnowledgeBase(
        knowledge_base_id=knowledge_base_id,
        name=f"租约集成测试-{new_prefixed_ulid('test_')}"[:128],
        description=None,
        status="enabled",
        default_rag_profile=profile,
        created_at=now,
        updated_at=now,
    )


async def _insert_queued_job(
    database_url: str,
    knowledge_base_id: str,
    document_id: str,
    job_id: str,
    profile: RagProfileReference,
) -> None:
    connection = await asyncpg.connect(database_url)
    try:
        await connection.execute(
            """
            INSERT INTO rag.document (
                document_id, knowledge_base_id, filename, media_type, content_hash, storage_path,
                rag_profile_id, rag_profile_version, status, metadata
            ) VALUES ($1, $2, 'lease.txt', 'text/plain', repeat('a', 64), '/tmp/lease.txt',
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
                document_id, version, rag_profile_id, rag_profile_version, content_hash,
                status, knowledge_base_index_version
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


async def _delete_knowledge_base(database_url: str, knowledge_base_id: str) -> None:
    connection = await asyncpg.connect(database_url)
    try:
        await connection.execute(
            "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", knowledge_base_id
        )
    finally:
        await connection.close()
