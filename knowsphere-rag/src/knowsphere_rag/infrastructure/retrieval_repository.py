"""基于 pgvector 的活动知识库索引检索。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from knowsphere_rag.bootstrap.config import DatabaseSettings
from knowsphere_rag.domain.retrieval import (
    ActiveKnowledgeBaseIndex,
    RetrievalCandidate,
)


class PostgresRetrievalRepository:
    def __init__(self, database: DatabaseSettings) -> None:
        self._database = database

    async def active_indexes(
        self, knowledge_base_ids: list[str]
    ) -> list[ActiveKnowledgeBaseIndex]:
        async with self._connection() as connection:
            rows = await connection.fetch(
                """
                SELECT index_version.knowledge_base_id, index_version.version,
                       index_version.embedding_model_alias, index_version.embedding_dimension,
                       index_version.rag_profile_id, index_version.rag_profile_version,
                       profile.retrieval_config, profile.generation_config,
                       COALESCE((
                           SELECT jsonb_agg(document.document_id || ':' || document.active_index_version)
                           FROM rag.document document
                           JOIN rag.document_index_version document_index
                             ON document_index.document_id = document.document_id
                            AND document_index.version = document.active_index_version
                           WHERE document.knowledge_base_id = index_version.knowledge_base_id
                             AND document.status = 'indexed'
                             AND document_index.status = 'indexed'
                             AND document_index.knowledge_base_index_version = index_version.version
                       ), '[]'::jsonb) AS active_document_version_keys,
                       COALESCE((
                           SELECT jsonb_object_agg(
                               document.document_id || ':' || document.active_index_version,
                               document_index.published_claim_token
                           )
                           FROM rag.document document
                           JOIN rag.document_index_version document_index
                             ON document_index.document_id = document.document_id
                            AND document_index.version = document.active_index_version
                           WHERE document.knowledge_base_id = index_version.knowledge_base_id
                             AND document.status = 'indexed'
                             AND document_index.status = 'indexed'
                             AND document_index.knowledge_base_index_version = index_version.version
                             AND document_index.published_claim_token IS NOT NULL
                       ), '{}'::jsonb) AS active_document_claim_tokens
                FROM rag.knowledge_base_index_version index_version
                JOIN rag.knowledge_base kb ON kb.knowledge_base_id = index_version.knowledge_base_id
                JOIN rag.rag_profile profile
                  ON profile.profile_id = index_version.rag_profile_id
                 AND profile.version = index_version.rag_profile_version
                WHERE index_version.knowledge_base_id = ANY($1::varchar[])
                  AND index_version.version = kb.active_index_version
                  AND index_version.status = 'active'
                  AND kb.status = 'enabled'
                """,
                knowledge_base_ids,
            )
        return [
            ActiveKnowledgeBaseIndex(
                knowledge_base_id=row["knowledge_base_id"],
                index_version=row["version"],
                embedding_model_alias=row["embedding_model_alias"],
                embedding_dimension=row["embedding_dimension"],
                rag_profile_id=row["rag_profile_id"],
                rag_profile_version=row["rag_profile_version"],
                retrieval_config=_json_object(row["retrieval_config"]),
                generation_config=_json_object(row["generation_config"]),
                active_document_version_keys=tuple(
                    _json_list(row["active_document_version_keys"])
                ),
                active_document_claim_tokens=_json_string_map(
                    row["active_document_claim_tokens"]
                ),
            )
            for row in rows
        ]

    async def record(
        self,
        *,
        request_id: str,
        indexes: list[ActiveKnowledgeBaseIndex],
        status: str,
        candidates: list[RetrievalCandidate],
        reranker_degraded: bool,
        timings_ms: dict[str, float],
        debug_payload: dict[str, Any] | None,
    ) -> None:
        profile = indexes[0]
        async with self._connection() as connection:
            await connection.execute(
                """
                INSERT INTO rag.retrieval_trace (
                    request_id, rag_profile_id, rag_profile_version, knowledge_base_indexes,
                    embedding_model_alias, status, reranker_degraded, timings_ms,
                    candidate_summary, debug_payload
                ) VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, $8::jsonb, $9::jsonb, $10::jsonb)
                ON CONFLICT (request_id) DO NOTHING
                """,
                request_id,
                profile.rag_profile_id,
                profile.rag_profile_version,
                json.dumps({index.knowledge_base_id: index.index_version for index in indexes}),
                profile.embedding_model_alias,
                status,
                reranker_degraded,
                json.dumps(timings_ms),
                json.dumps([
                    {"chunk_id": item.chunk_id, "vector_score": item.vector_score,
                     "rerank_score": item.rerank_score}
                    for item in candidates
                ]),
                json.dumps(debug_payload) if debug_payload is not None else None,
            )

    @asynccontextmanager
    async def _connection(self):
        connection = await asyncpg.connect(
            self._database.asyncpg_url(), timeout=self._database.connect_timeout_seconds
        )
        try:
            yield connection
        finally:
            await connection.close()


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("数据库 JSONB 字段必须为对象")
    return value


def _json_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("数据库 JSONB 字段必须为字符串数组")
    return value


def _json_string_map(value: Any) -> dict[str, str]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    ):
        raise ValueError("数据库 JSONB 字段必须为字符串映射")
    return value
