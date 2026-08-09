"""检索用例：活动索引隔离、Metadata 过滤、重排与最小调试追踪。"""

from __future__ import annotations

import time
from typing import Any, Protocol

from knowsphere_rag.domain.retrieval import (
    ActiveKnowledgeBaseIndex,
    RetrievalCandidate,
    RetrievalResult,
)
from knowsphere_rag.infrastructure.model_clients import ModelClientError, RerankResult


class RetrievalRepository(Protocol):
    async def active_indexes(
        self, knowledge_base_ids: list[str]
    ) -> list[ActiveKnowledgeBaseIndex]: ...

    async def search(
        self,
        *,
        indexes: list[ActiveKnowledgeBaseIndex],
        query_vector: list[float],
        metadata_filter: dict[str, Any],
        limit: int,
    ) -> list[RetrievalCandidate]: ...


class EmbeddingPort(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class RerankerPort(Protocol):
    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]: ...


class QueryRewriterPort(Protocol):
    async def rewrite(self, query: str) -> str: ...


class RetrievalTraceRecorder(Protocol):
    async def record(self, *, request_id: str, indexes: list[ActiveKnowledgeBaseIndex], status: str,
                     candidates: list[RetrievalCandidate], reranker_degraded: bool,
                     timings_ms: dict[str, float], debug_payload: dict[str, Any] | None) -> None: ...


class IncompatibleKnowledgeBaseIndexesError(ValueError):
    pass


class RetrievalService:
    def __init__(
        self,
        repository: RetrievalRepository,
        embedding: EmbeddingPort,
        reranker: RerankerPort | None = None,
        query_rewriter: QueryRewriterPort | None = None,
        trace_recorder: RetrievalTraceRecorder | None = None,
    ) -> None:
        self._repository = repository
        self._embedding = embedding
        self._reranker = reranker
        self._query_rewriter = query_rewriter
        self._trace_recorder = trace_recorder

    async def retrieve(
        self,
        *,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
        request_id: str = "req_unknown",
    ) -> RetrievalResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query 不能为空")
        if not 1 <= len(knowledge_base_ids) <= 10:
            raise ValueError("knowledge_base_ids 必须包含 1 到 10 个知识库")
        _validate_metadata_filter(metadata_filter)
        started = time.perf_counter()
        indexes = await self._repository.active_indexes(knowledge_base_ids)
        if len(indexes) != len(set(knowledge_base_ids)):
            raise ValueError("存在不存在或未启用的知识库")
        _assert_compatible(indexes)
        config = indexes[0].retrieval_config
        rewritten_query = normalized_query
        rewrite_reason = None
        if config.get("query_rewrite_enabled", False):
            if self._query_rewriter is None:
                rewrite_reason = "rewriter_not_configured"
            else:
                try:
                    candidate = (await self._query_rewriter.rewrite(normalized_query)).strip()
                    if candidate:
                        rewritten_query = candidate
                    else:
                        rewrite_reason = "empty_rewrite"
                except ModelClientError:
                    rewrite_reason = "rewriter_unavailable"
        embedding_started = time.perf_counter()
        embeddings = await self._embedding.embed([rewritten_query])
        if len(embeddings) != 1 or not embeddings[0]:
            raise ModelClientError("embedding", "Embedding 服务未返回查询向量")
        query_vector = embeddings[0]
        expected_dimension = indexes[0].embedding_dimension
        if expected_dimension is not None and len(query_vector) != expected_dimension:
            raise IncompatibleKnowledgeBaseIndexesError("查询向量维度与活动知识库索引不一致")
        top_k = int(config.get("top_k", 10))
        threshold = float(config.get("min_vector_score", 0))
        candidates = await self._repository.search(
            indexes=indexes,
            query_vector=query_vector,
            metadata_filter=metadata_filter,
            limit=top_k,
        )
        candidates = [candidate for candidate in candidates if candidate.vector_score >= threshold]
        retrieved_candidates = list(candidates)
        reranker_degraded = False
        rerank_started = time.perf_counter()
        if candidates and config.get("reranker_enabled", True):
            if self._reranker is None:
                reranker_degraded = True
            else:
                try:
                    candidates = await self._rerank(rewritten_query, candidates)
                except ModelClientError:
                    if config.get("reranker_required", False):
                        raise
                    reranker_degraded = True
        status = "sufficient" if candidates else "insufficient"
        timings_ms = {
            "embedding": round((rerank_started - embedding_started) * 1000, 2),
            "rerank": round((time.perf_counter() - rerank_started) * 1000, 2),
            "total": round((time.perf_counter() - started) * 1000, 2),
        }
        debug_payload = None
        if debug:
            debug_payload = {
                "query_rewrite": {
                    "applied": rewritten_query != normalized_query,
                    "query": _redact(rewritten_query),
                    "fallback_reason": rewrite_reason,
                },
                "candidates": [
                    {
                        "chunk_id": candidate.chunk_id,
                        "document_id": candidate.document_id,
                        "vector_score": candidate.vector_score,
                        "rerank_score": candidate.rerank_score,
                    }
                    for candidate in candidates
                ],
                "retrieval_candidates": [
                    {"chunk_id": candidate.chunk_id, "vector_score": candidate.vector_score}
                    for candidate in retrieved_candidates
                ],
                "reranked_candidates": [
                    {
                        "chunk_id": candidate.chunk_id,
                        "vector_score": candidate.vector_score,
                        "rerank_score": candidate.rerank_score,
                    }
                    for candidate in candidates
                ],
                "timings_ms": timings_ms,
            }
        result = RetrievalResult(
            status=status,
            candidates=candidates,
            reranker_degraded=reranker_degraded,
            debug=debug_payload,
            context_max_tokens=int(indexes[0].generation_config.get("context_max_tokens", 6000)),
        )
        if self._trace_recorder:
            await self._trace_recorder.record(
                request_id=request_id,
                indexes=indexes,
                status=status,
                candidates=candidates,
                reranker_degraded=reranker_degraded,
                timings_ms=timings_ms,
                debug_payload=debug_payload,
            )
        return result

    async def _rerank(
        self, query: str, candidates: list[RetrievalCandidate]
    ) -> list[RetrievalCandidate]:
        assert self._reranker is not None
        results = await self._reranker.rerank(query, [candidate.content for candidate in candidates])
        by_index = {result.index: result.score for result in results if 0 <= result.index < len(candidates)}
        reranked = [
            RetrievalCandidate(
                chunk_id=candidate.chunk_id,
                document_id=candidate.document_id,
                content=candidate.content,
                metadata=candidate.metadata,
                vector_score=candidate.vector_score,
                rerank_score=by_index.get(index),
            )
            for index, candidate in enumerate(candidates)
            if index in by_index
        ]
        return sorted(reranked, key=lambda candidate: candidate.rerank_score or 0, reverse=True)


def _assert_compatible(indexes: list[ActiveKnowledgeBaseIndex]) -> None:
    aliases = {index.embedding_model_alias for index in indexes}
    dimensions = {index.embedding_dimension for index in indexes}
    if len(aliases) != 1 or len(dimensions) != 1 or None in dimensions:
        raise IncompatibleKnowledgeBaseIndexesError("联合检索要求相同的 Embedding 模型别名和维度")


def _validate_metadata_filter(metadata_filter: dict[str, Any]) -> None:
    if len(metadata_filter) > 10:
        raise ValueError("metadata_filter 最多包含 10 个字段")
    for key, value in metadata_filter.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise ValueError("metadata_filter 字段名无效")
        if not isinstance(value, (str, int, float, bool)) and value is not None:
            raise ValueError("metadata_filter 仅支持等值标量过滤")


def _redact(value: str) -> str:
    return value[:128] + ("…" if len(value) > 128 else "")
