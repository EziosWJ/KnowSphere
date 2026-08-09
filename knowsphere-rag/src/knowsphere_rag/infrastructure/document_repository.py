"""PostgreSQL 中 RAG 文档、索引版本和任务的持久化。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from knowsphere_rag.domain.documents import (
    Chunk,
    ClaimedIndexJob,
    Document,
    DocumentIndexVersion,
    DocumentSubmission,
    IndexJob,
)
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference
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
                existing = await self._find_existing(
                    connection,
                    submission.document,
                    idempotency_key=idempotency_key,
                )
                if existing:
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

    async def create_reindex(self, document: Document) -> DocumentSubmission:
        async with self._connection() as connection:
            async with connection.transaction():
                await connection.fetchrow(
                    "SELECT document_id FROM rag.document WHERE document_id = $1 FOR UPDATE",
                    document.document_id,
                )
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
                    job_id=new_prefixed_ulid("job_"),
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
            row = await connection.fetchrow(
                """
                DELETE FROM rag.document
                WHERE knowledge_base_id = $1 AND document_id = $2
                RETURNING *
                """,
                knowledge_base_id,
                document_id,
            )
        return _to_document(row) if row else None

    async def claim_next_job(self) -> ClaimedIndexJob | None:
        async with self._connection() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT j.job_id, j.document_id, j.document_index_version, j.status AS job_status,
                           d.*, iv.status AS index_status, iv.chunk_count,
                           iv.knowledge_base_index_version, p.index_config
                    FROM rag.index_job j
                    JOIN rag.document d ON d.document_id = j.document_id
                    JOIN rag.document_index_version iv
                      ON iv.document_id = j.document_id AND iv.version = j.document_index_version
                    JOIN rag.rag_profile p
                      ON p.profile_id = iv.rag_profile_id AND p.version = iv.rag_profile_version
                    WHERE j.status = 'queued'
                    ORDER BY j.queued_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                    """
                )
                if row is None:
                    return None
                await connection.execute(
                    """
                    UPDATE rag.index_job
                    SET status = 'running', attempts = attempts + 1, started_at = CURRENT_TIMESTAMP
                    WHERE job_id = $1
                    """,
                    row["job_id"],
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
                    "UPDATE rag.document_index_version SET status = 'indexing' WHERE document_id = $1 AND version = $2",
                    row["document_id"], row["document_index_version"],
                )
        submission = _to_submission(row, created=False)
        return ClaimedIndexJob(
            job=IndexJob(
                job_id=row["job_id"],
                document_id=row["document_id"],
                document_index_version=row["document_index_version"],
                status="running",
            ),
            document=submission.document,
            index_version=submission.index_version,
            index_config=_json_object(row["index_config"]),
        )

    async def complete_job(self, claimed: ClaimedIndexJob, chunks: list[Chunk]) -> None:
        async with self._connection() as connection:
            async with connection.transaction():
                expected_dimension = await connection.fetchval(
                    """
                    SELECT index_version.embedding_dimension
                    FROM rag.document_index_version document_index
                    JOIN rag.document document ON document.document_id = document_index.document_id
                    JOIN rag.knowledge_base_index_version index_version
                      ON index_version.knowledge_base_id = document.knowledge_base_id
                     AND index_version.version = document_index.knowledge_base_index_version
                    WHERE document_index.document_id = $1 AND document_index.version = $2
                    """,
                    claimed.document.document_id,
                    claimed.index_version.version,
                )
                if expected_dimension is None or any(
                    len(chunk.embedding) != expected_dimension for chunk in chunks
                ):
                    raise ValueError("Embedding 维度与知识库活动索引不一致")
                for chunk in chunks:
                    await connection.execute(
                        """
                        INSERT INTO rag.chunk (
                            chunk_id, document_id, document_index_version, ordinal, content, metadata, embedding
                        ) VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::vector)
                        """,
                        chunk.chunk_id, chunk.document_id, chunk.document_index_version, chunk.ordinal,
                        chunk.content, json.dumps(chunk.metadata), _vector_literal(chunk.embedding),
                    )
                await connection.execute(
                    """
                    UPDATE rag.document_index_version
                    SET status = 'indexed', chunk_count = $3
                    WHERE document_id = $1 AND version = $2
                    """,
                    claimed.document.document_id, claimed.index_version.version, len(chunks),
                )
                await connection.execute(
                    """
                    UPDATE rag.document
                    SET status = 'indexed', active_index_version = $2, updated_at = CURRENT_TIMESTAMP
                    WHERE document_id = $1
                    """,
                    claimed.document.document_id, claimed.index_version.version,
                )
                await connection.execute(
                    """
                    UPDATE rag.index_job SET status = 'succeeded', finished_at = CURRENT_TIMESTAMP
                    WHERE job_id = $1
                    """,
                    claimed.job.job_id,
                )

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> None:
        async with self._connection() as connection:
            async with connection.transaction():
                await connection.execute(
                    "UPDATE rag.document_index_version SET status = 'failed' WHERE document_id = $1 AND version = $2",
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
                await connection.execute(
                    """
                    UPDATE rag.index_job
                    SET status = 'failed', error_code = $2, finished_at = CURRENT_TIMESTAMP
                    WHERE job_id = $1
                    """,
                    claimed.job.job_id, error_code,
                )

    async def _find_existing(
        self,
        connection: asyncpg.Connection,
        document: Document,
        *,
        idempotency_key: str | None,
    ) -> DocumentSubmission | None:
        if idempotency_key:
            row = await connection.fetchrow(
                """
                SELECT d.*, iv.version, iv.status AS index_status, iv.chunk_count,
                       j.job_id, j.status AS job_status
                FROM rag.document d
                JOIN rag.document_index_version iv ON iv.document_id = d.document_id
                JOIN rag.index_job j ON j.document_id = d.document_id
                    AND j.document_index_version = iv.version
                WHERE d.knowledge_base_id = $1 AND d.idempotency_key = $2
                ORDER BY iv.version DESC
                LIMIT 1
                """,
                document.knowledge_base_id,
                idempotency_key,
            )
        else:
            row = await connection.fetchrow(
                """
                SELECT d.*, iv.version, iv.status AS index_status, iv.chunk_count,
                       j.job_id, j.status AS job_status
                FROM rag.document d
                JOIN rag.document_index_version iv ON iv.document_id = d.document_id
                JOIN rag.index_job j ON j.document_id = d.document_id
                    AND j.document_index_version = iv.version
                WHERE d.knowledge_base_id = $1 AND d.content_hash = $2
                    AND d.rag_profile_id = $3 AND d.rag_profile_version = $4
                ORDER BY iv.version DESC
                LIMIT 1
                """,
                document.knowledge_base_id,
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
    )
    index_version = DocumentIndexVersion(
        document_id=document.document_id,
        version=row.get("version", row["document_index_version"]),
        rag_profile=profile,
        content_hash=row["content_hash"],
        status=row["index_status"],
        chunk_count=row["chunk_count"],
        knowledge_base_index_version=row.get("knowledge_base_index_version", 1),
    )
    job = IndexJob(
        job_id=row["job_id"],
        document_id=document.document_id,
        document_index_version=row.get("version", row["document_index_version"]),
        status=row["job_status"],
    )
    return DocumentSubmission(document=document, index_version=index_version, job=job, created=created)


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
    )


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(str(value) for value in vector) + "]"


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("数据库 JSONB 字段必须为对象")
    return value
