"""Haystack pgvector 官方 Writer/Retriever 的活动版本过滤验证。"""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg
from haystack import Document
from haystack.components.writers import DocumentWriter
from haystack_integrations.components.retrievers.pgvector import PgvectorEmbeddingRetriever

from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository
from knowsphere_rag.application.retrieval import _build_filters
from knowsphere_rag.infrastructure.retrieval_repository import PostgresRetrievalRepository


async def test_haystack_retriever_filters_active_document_version_and_metadata() -> None:
    settings = load_settings()
    kb_id = new_prefixed_ulid("kb_")
    document_id = new_prefixed_ulid("doc_")
    active_chunk_id = new_prefixed_ulid("chunk_")
    stale_claim_chunk_id = new_prefixed_ulid("chunk_")
    inactive_chunk_id = new_prefixed_ulid("chunk_")
    profile = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)
    knowledge_base = KnowledgeBase(
        knowledge_base_id=kb_id,
        name=f"检索集成测试-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=profile,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    store = create_haystack_document_store(settings.database)
    try:
        await PostgresKnowledgeBaseRepository(settings.database).create(knowledge_base)
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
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
            for version in (1, 2):
                await connection.execute(
                    """
                    INSERT INTO rag.document_index_version (
                        document_id, version, rag_profile_id, rag_profile_version, content_hash, status,
                        chunk_count, knowledge_base_index_version, published_claim_token
                    ) VALUES ($1, $2, $3, $4, repeat('a', 64), 'indexed', 1, 1, $5)
                    """,
                    document_id,
                    version,
                    profile.profile_id,
                    profile.version,
                    "claim-new" if version == 1 else None,
                )
        finally:
            await connection.close()

        vector = [1.0] + [0.0] * 1023
        await DocumentWriter(store).run_async(
            documents=[
                Document(
                    id=active_chunk_id,
                    content="活动版本",
                    embedding=vector,
                    meta={
                        "knowledge_base_id": kb_id,
                        "knowledge_base_index_version": 1,
                        "document_id": document_id,
                        "document_index_version": 1,
                        "document_version_key": f"{document_id}:1",
                        "index_claim_token": "claim-new",
                        "document_claim_key": f"{document_id}:1:claim-new",
                        "city": "A",
                    },
                ),
                Document(
                    id=stale_claim_chunk_id,
                    content="旧 claim 半成品",
                    embedding=vector,
                    meta={
                        "knowledge_base_id": kb_id,
                        "knowledge_base_index_version": 1,
                        "document_id": document_id,
                        "document_index_version": 1,
                        "document_version_key": f"{document_id}:1",
                        "index_claim_token": "claim-old",
                        "document_claim_key": f"{document_id}:1:claim-old",
                        "city": "A",
                    },
                ),
                Document(
                    id=inactive_chunk_id,
                    content="未活动版本",
                    embedding=vector,
                    meta={
                        "knowledge_base_id": kb_id,
                        "knowledge_base_index_version": 1,
                        "document_id": document_id,
                        "document_index_version": 2,
                        "document_version_key": f"{document_id}:2",
                        "city": "A",
                    },
                ),
            ]
        )
        indexes = await PostgresRetrievalRepository(settings.database).active_indexes([kb_id])
        assert indexes[0].active_document_version_keys == (f"{document_id}:1",)
        assert indexes[0].active_document_claim_tokens == {f"{document_id}:1": "claim-new"}
        filters = _build_filters(indexes, {"city": "A"})
        result = await PgvectorEmbeddingRetriever(document_store=store).run_async(
            query_embedding=vector, filters=filters, top_k=5
        )
        assert [document.id for document in result["documents"]] == [active_chunk_id]
    finally:
        await store.delete_documents_async(
            [active_chunk_id, stale_claim_chunk_id, inactive_chunk_id]
        )
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute("DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1", kb_id)
        finally:
            await connection.close()
