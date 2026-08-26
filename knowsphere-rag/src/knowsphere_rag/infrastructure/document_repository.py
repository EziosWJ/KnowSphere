"""PostgreSQL 中 RAG 文档、索引版本和任务的持久化。"""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from knowsphere_rag.domain.documents import (
    ClaimedIndexJob,
    Document,
    DocumentIndexVersion,
    DocumentStatus,
    DocumentSubmission,
    IndexJob,
)
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference
from knowsphere_rag.application.documents import DocumentConflictError
from knowsphere_rag.infrastructure.knowledge_base_repository import _to_knowledge_base
from knowsphere_rag.bootstrap.config import DatabaseSettings


class PostgresDocumentRepository:
    def __init__(self, database: DatabaseSettings) -> None:
        self._database = database

    async def get_knowledge_base(self, knowledge_base_id: str) -> KnowledgeBase | None:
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
                WHERE kb.knowledge_base_id = $1 AND kb.status = 'enabled'
                """,
                knowledge_base_id,
            )
        return _to_knowledge_base(row) if row else None

    async def create_or_reuse(
        self,
        submission: DocumentSubmission,
        *,
        idempotency_key: str | None,
    ) -> DocumentSubmission:
        async with self._connection() as connection:
            async with connection.transaction():
                lock_identity = idempotency_key or (
                    f"{submission.document.content_hash}:"
                    f"{submission.document.rag_profile.profile_id}:"
                    f"{submission.document.rag_profile.version}"
                )
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    f"{submission.document.knowledge_base_id}:{lock_identity}",
                )
                existing = await self._find_existing(
                    connection,
                    submission.document,
                    idempotency_key=idempotency_key,
                )
                if existing:
                    if _same_upstream_command(existing, submission, idempotency_key):
                        return existing
                    if idempotency_key is not None or (
                        existing.document.document_id == submission.document.document_id
                    ):
                        raise DocumentConflictError("文档身份、幂等键或内容与既有提交冲突")
                    return existing
                await connection.execute(
                    """
                    INSERT INTO rag.document (
                        document_id, knowledge_base_id, filename, media_type, content_hash,
                        storage_path, rag_profile_id, rag_profile_version, status, metadata,
                        idempotency_key
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11)
                    """,
                    submission.document.document_id,
                    submission.document.knowledge_base_id,
                    submission.document.filename,
                    submission.document.media_type,
                    submission.document.content_hash,
                    submission.document.storage_path,
                    submission.document.rag_profile.profile_id,
                    submission.document.rag_profile.version,
                    submission.document.status,
                    json.dumps(submission.document.metadata),
                    idempotency_key,
                )
                await connection.execute(
                    """
                    INSERT INTO rag.document_index_version (
                        document_id, version, rag_profile_id, rag_profile_version,
                        content_hash, status, knowledge_base_index_version
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7)
                    """,
                    submission.index_version.document_id,
                    submission.index_version.version,
                    submission.index_version.rag_profile.profile_id,
                    submission.index_version.rag_profile.version,
                    submission.index_version.content_hash,
                    submission.index_version.status,
                    submission.index_version.knowledge_base_index_version,
                )
                await connection.execute(
                    """
                    INSERT INTO rag.index_job (job_id, document_id, document_index_version, status)
                    VALUES ($1, $2, $3, $4)
                    """,
                    submission.job.job_id,
                    submission.job.document_id,
                    submission.job.document_index_version,
                    submission.job.status,
                )
        return submission

    async def get_document(self, knowledge_base_id: str, document_id: str) -> Document | None:
        async with self._connection() as connection:
            row = await connection.fetchrow(
                """
                SELECT * FROM rag.document
                WHERE knowledge_base_id = $1 AND document_id = $2
                """,
                knowledge_base_id,
                document_id,
            )
        return _to_document(row) if row else None

    async def get_document_status(
        self, knowledge_base_id: str, document_id: str
    ) -> DocumentStatus | None:
        async with self._connection() as connection:
            row = await connection.fetchrow(
                _status_query("d.knowledge_base_id = $1 AND d.document_id = $2"),
                knowledge_base_id,
                document_id,
            )
        return _to_status(row) if row else None

    async def get_index_job_status(self, job_id: str) -> DocumentStatus | None:
        async with self._connection() as connection:
            row = await connection.fetchrow(
                _status_query("j.job_id = $1"),
                job_id,
            )
        return _to_status(row) if row else None

    async def create_reindex(
        self, document: Document, *, idempotency_key: str | None = None
    ) -> DocumentSubmission:
        async with self._connection() as connection:
            async with connection.transaction():
                await connection.fetchrow(
                    "SELECT document_id FROM rag.document WHERE document_id = $1 FOR UPDATE",
                    document.document_id,
                )
                if idempotency_key is not None:
                    await connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                        f"{document.document_id}:{idempotency_key}",
                    )
                    existing = await connection.fetchrow(
                        """
                        SELECT d.*, iv.version, iv.status AS index_status, iv.chunk_count,
                               iv.knowledge_base_index_version,
                               iv.created_at AS index_created_at, iv.published_claim_token,
                               j.job_id, j.document_index_version, j.status AS job_status,
                               j.attempts, j.queued_at, j.started_at, j.finished_at,
                               j.error_code, j.error_stage, j.error_message,
                               j.lease_expires_at, j.last_claimed_by, j.claim_token
                        FROM rag.index_job j
                        JOIN rag.document d ON d.document_id = j.document_id
                        JOIN rag.document_index_version iv
                          ON iv.document_id = j.document_id
                         AND iv.version = j.document_index_version
                        WHERE j.job_id = $1 AND j.document_id = $2
                        """,
                        _reindex_job_id(document.document_id, idempotency_key),
                        document.document_id,
                    )
                    if existing:
                        return _to_submission(existing, created=False)
                active_knowledge_base_index_version = await connection.fetchval(
                    "SELECT active_index_version FROM rag.knowledge_base WHERE knowledge_base_id = $1",
                    document.knowledge_base_id,
                )
                next_version = await connection.fetchval(
                    """
                    SELECT COALESCE(MAX(version), 0) + 1
                    FROM rag.document_index_version
                    WHERE document_id = $1
                    """,
                    document.document_id,
                )
                version = DocumentIndexVersion(
                    document_id=document.document_id,
                    version=int(next_version),
                    rag_profile=document.rag_profile,
                    content_hash=document.content_hash,
                    status="queued",
                    chunk_count=None,
                    knowledge_base_index_version=int(active_knowledge_base_index_version),
                )
                job = IndexJob(
                    job_id=(
                        _reindex_job_id(document.document_id, idempotency_key)
                        if idempotency_key is not None
                        else new_prefixed_ulid("job_")
                    ),
                    document_id=document.document_id,
                    document_index_version=version.version,
                    status="queued",
                )
                await connection.execute(
                    """
                    INSERT INTO rag.document_index_version (
                        document_id, version, rag_profile_id, rag_profile_version, content_hash, status,
                        knowledge_base_index_version
                    ) VALUES ($1, $2, $3, $4, $5, 'queued', $6)
                    """,
                    version.document_id, version.version, version.rag_profile.profile_id,
                    version.rag_profile.version, version.content_hash, version.knowledge_base_index_version,
                )
                await connection.execute(
                    """
                    INSERT INTO rag.index_job (job_id, document_id, document_index_version, status)
                    VALUES ($1, $2, $3, 'queued')
                    """,
                    job.job_id, job.document_id, job.document_index_version,
                )
        return DocumentSubmission(document=document, index_version=version, job=job, created=True)

    async def delete_document(self, knowledge_base_id: str, document_id: str) -> Document | None:
        async with self._connection() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT * FROM rag.document
                    WHERE knowledge_base_id = $1 AND document_id = $2
                    FOR UPDATE
                    """,
                    knowledge_base_id,
                    document_id,
                )
                if row is None:
                    return None
                # Keep the document row (and its storage_path locator) until
                # all execution children are explicitly removed. This avoids
                # depending on FK cascades and makes a failed retry resolvable.
                await connection.execute(
                    "DELETE FROM rag.index_job WHERE document_id = $1",
                    document_id,
                )
                await connection.execute(
                    "DELETE FROM rag.document_index_version WHERE document_id = $1",
                    document_id,
                )
                await connection.execute(
                    "DELETE FROM rag.document WHERE knowledge_base_id = $1 AND document_id = $2",
                    knowledge_base_id,
                    document_id,
                )
        return _to_document(row) if row else None

    async def claim_next_job(
        self,
        worker_id: str = "indexing",
        lease_seconds: float = 60,
        max_attempts: int = 3,
    ) -> ClaimedIndexJob | None:
        if not worker_id or len(worker_id) > 128:
            raise ValueError("worker_id 必须为 1 到 128 个字符")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds 必须大于 0")
        if max_attempts < 1:
            raise ValueError("max_attempts 必须至少为 1")
        async with self._connection() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    _claim_query(
                        """
                        j.status = 'queued'
                        OR (
                            j.status = 'running'
                            AND (j.lease_expires_at IS NULL OR j.lease_expires_at <= CURRENT_TIMESTAMP)
                        )
                        """
                    )
                    + " ORDER BY j.queued_at, j.job_id FOR UPDATE OF j SKIP LOCKED LIMIT 1"
                )
                if row is None:
                    return None
                if int(row["attempts"] or 0) >= max_attempts:
                    await self._mark_attempts_exhausted(connection, row)
                    return None
                claim_token = new_prefixed_ulid("claim_")
                await connection.execute(
                    """
                    UPDATE rag.index_job
                    SET status = 'running', attempts = attempts + 1,
                        started_at = CURRENT_TIMESTAMP, finished_at = NULL,
                        lease_expires_at = CURRENT_TIMESTAMP + ($2 * INTERVAL '1 second'),
                        last_claimed_by = $3,
                        claim_token = $4,
                        error_code = NULL, error_stage = NULL, error_message = NULL
                    WHERE job_id = $1
                    """,
                    row["job_id"], lease_seconds, worker_id, claim_token,
                )
                await connection.execute(
                    """
                    UPDATE rag.document
                    SET status = CASE WHEN active_index_version IS NULL THEN 'indexing' ELSE status END,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE document_id = $1
                    """,
                    row["document_id"],
                )
                await connection.execute(
                    "UPDATE rag.document_index_version "
                    "SET status = 'indexing', published_claim_token = NULL "
                    "WHERE document_id = $1 AND version = $2",
                    row["document_id"], row["document_index_version"],
                )
                row = await connection.fetchrow(
                    _claim_query("j.job_id = $1"),
                    row["job_id"],
                )
        if row is None:
            return None
        submission = _to_submission(row, created=False)
        return ClaimedIndexJob(
            job=submission.job,
            document=submission.document,
            index_version=submission.index_version,
            index_config=_json_object(row["index_config"]),
        )

    async def renew_lease(
        self,
        claimed: ClaimedIndexJob,
        worker_id: str,
        lease_seconds: float,
    ) -> bool:
        if not worker_id or len(worker_id) > 128:
            raise ValueError("worker_id 必须为 1 到 128 个字符")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds 必须大于 0")
        async with self._connection() as connection:
            row = await connection.fetchrow(
                """
                UPDATE rag.index_job
                SET lease_expires_at = CURRENT_TIMESTAMP + ($3 * INTERVAL '1 second')
                WHERE job_id = $1
                  AND status = 'running'
                  AND last_claimed_by = $2
                  AND claim_token = $4
                  AND lease_expires_at > CURRENT_TIMESTAMP
                RETURNING lease_expires_at
                """,
                claimed.job.job_id,
                worker_id,
                lease_seconds,
                claimed.job.claim_token,
            )
        return row is not None

    async def complete_job(self, claimed: ClaimedIndexJob, chunk_count: int) -> bool:
        async with self._connection() as connection:
            async with connection.transaction():
                if chunk_count < 1:
                    raise ValueError("chunk_count 必须大于 0")
                worker_id = claimed.job.last_claimed_by
                claim_token = claimed.job.claim_token
                if not worker_id or not claim_token:
                    return False
                completed = await connection.fetchrow(
                    """
                    UPDATE rag.index_job
                    SET status = 'succeeded', lease_expires_at = NULL, claim_token = NULL,
                        finished_at = CURRENT_TIMESTAMP,
                        error_code = NULL, error_stage = NULL, error_message = NULL
                    WHERE job_id = $1
                      AND status = 'running'
                      AND last_claimed_by = $2
                      AND claim_token = $3
                      AND lease_expires_at > CURRENT_TIMESTAMP
                    RETURNING job_id
                    """,
                    claimed.job.job_id,
                    worker_id,
                    claim_token,
                )
                if completed is None:
                    return False
                await connection.execute(
                    """
                    UPDATE rag.document_index_version
                    SET status = 'indexed', chunk_count = $3, published_claim_token = $4
                    WHERE document_id = $1 AND version = $2
                    """,
                    claimed.document.document_id,
                    claimed.index_version.version,
                    chunk_count,
                    claim_token,
                )
                await connection.execute(
                    """
                    UPDATE rag.document
                    SET status = 'indexed', active_index_version = $2, updated_at = CURRENT_TIMESTAMP
                    WHERE document_id = $1
                      AND (active_index_version IS NULL OR active_index_version < $2)
                    """,
                    claimed.document.document_id, claimed.index_version.version,
                )
        return True

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> bool:
        async with self._connection() as connection:
            async with connection.transaction():
                worker_id = claimed.job.last_claimed_by
                claim_token = claimed.job.claim_token
                if not worker_id or not claim_token:
                    return False
                failed = await connection.fetchrow(
                    """
                    UPDATE rag.index_job
                    SET status = 'failed', lease_expires_at = NULL, claim_token = NULL,
                        error_code = $4, error_stage = 'worker',
                        error_message = $5, finished_at = CURRENT_TIMESTAMP
                    WHERE job_id = $1
                      AND status = 'running'
                      AND last_claimed_by = $2
                      AND claim_token = $3
                      AND lease_expires_at > CURRENT_TIMESTAMP
                    RETURNING job_id
                    """,
                    claimed.job.job_id,
                    worker_id,
                    claim_token,
                    error_code,
                    _safe_error_message(error_code),
                )
                if failed is None:
                    return False
                await connection.execute(
                    "UPDATE rag.document_index_version "
                    "SET status = 'failed', published_claim_token = NULL "
                    "WHERE document_id = $1 AND version = $2",
                    claimed.document.document_id, claimed.index_version.version,
                )
                await connection.execute(
                    """
                    UPDATE rag.document
                    SET status = CASE WHEN active_index_version IS NULL THEN 'failed' ELSE status END,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE document_id = $1
                    """,
                    claimed.document.document_id,
                )
        return True

    async def _mark_attempts_exhausted(
        self, connection: asyncpg.Connection, row: Any
    ) -> None:
        await connection.execute(
            """
            UPDATE rag.document_index_version
            SET status = 'failed', published_claim_token = NULL
            WHERE document_id = $1 AND version = $2
            """,
            row["document_id"],
            row["document_index_version"],
        )
        await connection.execute(
            """
            UPDATE rag.document
            SET status = CASE WHEN active_index_version IS NULL THEN 'failed' ELSE status END,
                updated_at = CURRENT_TIMESTAMP
            WHERE document_id = $1
            """,
            row["document_id"],
        )
        await connection.execute(
            """
            UPDATE rag.index_job
            SET status = 'failed', lease_expires_at = NULL, claim_token = NULL,
                error_code = 'WORKER_LEASE_EXHAUSTED', error_stage = 'worker',
                error_message = $2, finished_at = CURRENT_TIMESTAMP
            WHERE job_id = $1
            """,
            row["job_id"],
            _safe_error_message("WORKER_LEASE_EXHAUSTED"),
        )

    async def _find_existing(
        self,
        connection: asyncpg.Connection,
        document: Document,
        *,
        idempotency_key: str | None,
    ) -> DocumentSubmission | None:
        row = await connection.fetchrow(
            """
            SELECT d.*, iv.version, iv.status AS index_status, iv.chunk_count,
                   j.job_id, j.status AS job_status
            FROM rag.document d
            JOIN rag.document_index_version iv ON iv.document_id = d.document_id
            JOIN rag.index_job j ON j.document_id = d.document_id
                AND j.document_index_version = iv.version
            WHERE d.knowledge_base_id = $1
              AND (
                    d.document_id = $2
                    OR ($3::varchar IS NOT NULL AND d.idempotency_key = $3)
                    OR (
                        d.content_hash = $4
                        AND d.rag_profile_id = $5
                        AND d.rag_profile_version = $6
                    )
              )
            ORDER BY iv.version DESC
            LIMIT 1
            """,
            document.knowledge_base_id,
            document.document_id,
            idempotency_key,
            document.content_hash,
            document.rag_profile.profile_id,
            document.rag_profile.version,
        )
        return _to_submission(row, created=False) if row else None

    @asynccontextmanager
    async def _connection(self):
        connection = await asyncpg.connect(
            self._database.asyncpg_url(), timeout=self._database.connect_timeout_seconds
        )
        try:
            yield connection
        finally:
            await connection.close()


def _to_submission(row: Any, *, created: bool) -> DocumentSubmission:
    version = row.get("version")
    if version is None:
        version = row["document_index_version"]
    profile = RagProfileReference(
        profile_id=row["rag_profile_id"], version=row["rag_profile_version"]
    )
    document = Document(
        document_id=row["document_id"],
        knowledge_base_id=row["knowledge_base_id"],
        filename=row["filename"],
        media_type=row["media_type"],
        content_hash=row["content_hash"],
        storage_path=row["storage_path"],
        rag_profile=profile,
        status=row["status"],
        active_index_version=row["active_index_version"],
        metadata=_json_object(row["metadata"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        idempotency_key=row.get("idempotency_key"),
    )
    index_version = DocumentIndexVersion(
        document_id=document.document_id,
        version=version,
        rag_profile=profile,
        content_hash=row["content_hash"],
        status=row["index_status"],
        chunk_count=row["chunk_count"],
        knowledge_base_index_version=row.get("knowledge_base_index_version", 1),
        created_at=row.get("index_created_at"),
        published_claim_token=row.get("published_claim_token"),
    )
    job = IndexJob(
        job_id=row["job_id"],
        document_id=document.document_id,
        document_index_version=version,
        status=row["job_status"],
        attempts=row.get("attempts", 0),
        queued_at=row.get("queued_at"),
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
        error_code=row.get("error_code"),
        error_stage=row.get("error_stage"),
        error_message=row.get("error_message"),
        lease_expires_at=row.get("lease_expires_at"),
        last_claimed_by=row.get("last_claimed_by"),
        claim_token=row.get("claim_token"),
    )
    return DocumentSubmission(document=document, index_version=index_version, job=job, created=created)


def _claim_query(where: str) -> str:
    return f"""
        SELECT j.job_id, j.document_id, j.document_index_version,
               j.status AS job_status, j.attempts, j.queued_at, j.started_at,
               j.finished_at, j.error_code, j.error_stage, j.error_message,
               j.lease_expires_at, j.last_claimed_by, j.claim_token,
               d.*, iv.version, iv.status AS index_status, iv.chunk_count,
               iv.knowledge_base_index_version, iv.published_claim_token,
               p.index_config
        FROM rag.index_job j
        JOIN rag.document d ON d.document_id = j.document_id
        JOIN rag.document_index_version iv
          ON iv.document_id = j.document_id AND iv.version = j.document_index_version
        JOIN rag.rag_profile p
          ON p.profile_id = iv.rag_profile_id AND p.version = iv.rag_profile_version
        WHERE {where}
    """


def _status_query(where: str) -> str:
    return f"""
        SELECT d.document_id, d.knowledge_base_id, d.filename, d.media_type,
               d.content_hash, d.storage_path, d.rag_profile_id, d.rag_profile_version,
               d.status, d.active_index_version, d.metadata, d.idempotency_key,
               active_iv.chunk_count AS active_chunk_count,
               d.created_at, d.updated_at,
               iv.version AS index_version, iv.rag_profile_id AS index_rag_profile_id,
               iv.rag_profile_version AS index_rag_profile_version,
               iv.content_hash AS index_content_hash, iv.status AS index_status,
               iv.chunk_count, iv.knowledge_base_index_version,
               iv.created_at AS index_created_at, iv.published_claim_token,
               j.job_id, j.document_index_version AS job_document_index_version,
               j.status AS job_status, j.attempts, j.queued_at, j.started_at,
               j.finished_at, j.error_code, j.error_stage, j.error_message,
               j.lease_expires_at, j.last_claimed_by, j.claim_token
        FROM rag.document d
        JOIN rag.document_index_version iv ON iv.document_id = d.document_id
        JOIN rag.index_job j ON j.document_id = iv.document_id
                            AND j.document_index_version = iv.version
        LEFT JOIN rag.document_index_version active_iv
          ON active_iv.document_id = d.document_id
         AND active_iv.version = d.active_index_version
        WHERE {where}
        ORDER BY iv.version DESC
        LIMIT 1
    """


def _to_status(row: Any) -> DocumentStatus:
    profile = RagProfileReference(
        profile_id=row["rag_profile_id"], version=row["rag_profile_version"]
    )
    index_profile = RagProfileReference(
        profile_id=row["index_rag_profile_id"], version=row["index_rag_profile_version"]
    )
    index_version = DocumentIndexVersion(
        document_id=row["document_id"],
        version=row["index_version"],
        rag_profile=index_profile,
        content_hash=row["index_content_hash"],
        status=row["index_status"],
        chunk_count=row["chunk_count"],
        knowledge_base_index_version=row["knowledge_base_index_version"],
        created_at=row["index_created_at"],
        published_claim_token=row.get("published_claim_token"),
    )
    job = IndexJob(
        job_id=row["job_id"],
        document_id=row["document_id"],
        document_index_version=row["job_document_index_version"],
        status=row["job_status"],
        attempts=row["attempts"],
        queued_at=row["queued_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        error_code=row.get("error_code"),
        error_stage=row.get("error_stage"),
        error_message=row.get("error_message"),
        lease_expires_at=row.get("lease_expires_at"),
        last_claimed_by=row.get("last_claimed_by"),
        claim_token=row.get("claim_token"),
    )
    return DocumentStatus(
        document_id=row["document_id"],
        knowledge_base_id=row["knowledge_base_id"],
        filename=row["filename"],
        media_type=row["media_type"],
        content_hash=row["content_hash"],
        status=row["status"],
        active_index_version=row["active_index_version"],
        active_chunk_count=row["active_chunk_count"],
        metadata=_json_object(row["metadata"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        index_version=index_version,
        index_job=job,
    )


def _to_document(row: Any) -> Document:
    profile = RagProfileReference(
        profile_id=row["rag_profile_id"], version=row["rag_profile_version"]
    )
    return Document(
        document_id=row["document_id"],
        knowledge_base_id=row["knowledge_base_id"],
        filename=row["filename"],
        media_type=row["media_type"],
        content_hash=row["content_hash"],
        storage_path=row["storage_path"],
        rag_profile=profile,
        status=row["status"],
        active_index_version=row["active_index_version"],
        metadata=_json_object(row["metadata"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        idempotency_key=row.get("idempotency_key"),
    )


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("数据库 JSONB 字段必须为对象")
    return value


def _same_upstream_command(existing: DocumentSubmission, requested: DocumentSubmission, key: str | None) -> bool:
    existing_document = existing.document
    requested_document = requested.document
    if existing_document.knowledge_base_id != requested_document.knowledge_base_id:
        return False
    if existing_document.content_hash != requested_document.content_hash:
        return False
    if existing_document.filename != requested_document.filename:
        return False
    if existing_document.media_type != requested_document.media_type:
        return False
    if existing_document.metadata != requested_document.metadata:
        return False
    if existing_document.rag_profile != requested_document.rag_profile:
        return False
    if key and existing_document.idempotency_key == key:
        return True
    return existing_document.document_id == requested_document.document_id


def _safe_error_message(code: str) -> str:
    return {
        "EMBEDDING_FAILED": "Embedding 模型执行失败",
        "DOCUMENT_PARSE_FAILED": "文档解析失败",
        "INDEXING_FAILED": "索引 Worker 执行失败",
        "WORKER_LEASE_EXHAUSTED": "索引 Worker 尝试次数已耗尽",
    }.get(code, "索引 Worker 执行失败")


def _reindex_job_id(document_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(f"{document_id}:{idempotency_key}".encode()).hexdigest()[:32]
    return f"job_{digest}"
