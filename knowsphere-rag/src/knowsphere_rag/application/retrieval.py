"""Haystack 检索 Pipeline 用例与 KnowSphere 领域结果映射。"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol

from haystack import AsyncPipeline, Document

from knowsphere_rag.application.deadline import RequestBudget, RequestBudgetExceeded
from knowsphere_rag.domain.retrieval import (
    ActiveKnowledgeBaseIndex,
    RetrievalCandidate,
    RetrievalResult,
)
from knowsphere_rag.infrastructure.model_clients import ModelClientError


class RetrievalRepository(Protocol):
    async def active_indexes(
        self, knowledge_base_ids: list[str]
    ) -> list[ActiveKnowledgeBaseIndex]: ...


class RetrievalPipelineFactory(Protocol):
    def retrieval_pipeline(self, profile_id: str, profile_version: int) -> AsyncPipeline: ...


class RetrievalTraceRecorder(Protocol):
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
    ) -> None: ...


class IncompatibleKnowledgeBaseIndexesError(ValueError):
    pass


class KnowledgeBaseIndexesUnavailableError(ValueError):
    def __init__(self, knowledge_base_ids: list[str]) -> None:
        super().__init__("知识库不存在、未启用或没有可检索的活动文档")
        self.knowledge_base_ids = knowledge_base_ids


class RetrievalService:
    def __init__(
        self,
        repository: RetrievalRepository,
        pipelines: RetrievalPipelineFactory,
        trace_recorder: RetrievalTraceRecorder | None = None,
    ) -> None:
        self._repository = repository
        self._pipelines = pipelines
        self._trace_recorder = trace_recorder

    async def retrieve(
        self,
        *,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
        request_id: str = "req_unknown",
        deadline: float | None = None,
        stage_cap_seconds: float | None = None,
        cleanup_margin_seconds: float = 0,
    ) -> RetrievalResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query 不能为空")
        if not 1 <= len(knowledge_base_ids) <= 10:
            raise ValueError("knowledge_base_ids 必须包含 1 到 10 个知识库")
        _validate_metadata_filter(metadata_filter)

        started = time.perf_counter()
        indexes = await self._repository.active_indexes(knowledge_base_ids)
        index_by_id = {index.knowledge_base_id: index for index in indexes}
        unavailable_ids = [
            knowledge_base_id
            for knowledge_base_id in dict.fromkeys(knowledge_base_ids)
            if knowledge_base_id not in index_by_id
            or not index_by_id[knowledge_base_id].active_document_version_keys
        ]
        if unavailable_ids:
            raise KnowledgeBaseIndexesUnavailableError(unavailable_ids)
        _assert_compatible(indexes)
        profile = indexes[0]
        config = profile.retrieval_config
        top_k = int(config.get("top_k", 10))
        rerank_top_k = int(config.get("rerank_top_k", 5))
        pipeline = self._pipelines.retrieval_pipeline(
            profile.rag_profile_id, profile.rag_profile_version
        )
        stage_timeout: float | None = None
        if stage_cap_seconds is not None:
            if deadline is None:
                stage_timeout = stage_cap_seconds
            else:
                stage_timeout = RequestBudget(
                    deadline=deadline,
                    cleanup_margin_seconds=cleanup_margin_seconds,
                ).stage_timeout("retrieval", stage_cap_seconds)
        pipeline_data = {
            "query_rewrite": {
                "query": normalized_query,
                "enabled": bool(config.get("query_rewrite_enabled", False)),
            },
            "retriever": {
                "filters": _build_filters(indexes, metadata_filter),
                "top_k": top_k,
            },
            "score_filter": {"min_score": float(config.get("min_vector_score", 0.0))},
            "reranker": {
                "enabled": bool(config.get("reranker_enabled", True)),
                "required": bool(config.get("reranker_required", False)),
                "top_k": rerank_top_k,
            },
        }
        if stage_timeout is not None:
            pipeline_data["reranker"]["stage_timeout_seconds"] = stage_timeout
        try:
            run = pipeline.run_async(
                data=pipeline_data,
                include_outputs_from={
                    "query_rewrite",
                    "query_embedder",
                    "retriever",
                    "score_filter",
                    "reranker",
                },
            )
            output = await asyncio.wait_for(run, timeout=stage_timeout) if stage_timeout is not None else await run
        except asyncio.TimeoutError as exc:
            raise RequestBudgetExceeded("retrieval") from exc
        except Exception as exc:
            if "query_embedder" in str(exc).lower() or "embedding" in str(exc).lower():
                raise ModelClientError("embedding", "Embedding 服务不可用或响应无效") from exc
            raise

        query_embedding = output["query_embedder"]["embedding"]
        if len(query_embedding) != profile.embedding_dimension:
            raise IncompatibleKnowledgeBaseIndexesError("查询向量维度与活动知识库索引不一致")
        retrieved_documents = output["score_filter"]["documents"]
        final_documents = output["reranker"]["documents"]
        degraded = bool(output["reranker"]["degraded"])
        reranker_applied = bool(config.get("reranker_enabled", True)) and not degraded
        candidates = [
            _to_candidate(document, reranker_applied=reranker_applied)
            for document in final_documents
        ]
        status = "sufficient" if candidates else "insufficient"
        timings_ms = {
            "embedding": 0.0,
            "rerank": 0.0,
            "total": round((time.perf_counter() - started) * 1000, 2),
        }
        rewrite = output["query_rewrite"]
        debug_payload = None
        if debug:
            debug_payload = {
                "query_rewrite": {
                    "applied": rewrite["query"] != normalized_query,
                    "query": _redact(rewrite["query"]),
                    "fallback_reason": rewrite["fallback_reason"] or None,
                },
                "retrieval_candidates": [
                    {
                        "chunk_id": document.id,
                        "vector_score": document.score,
                    }
                    for document in retrieved_documents
                ],
                "reranked_candidates": [
                    {
                        "chunk_id": candidate.chunk_id,
                        "vector_score": candidate.vector_score,
                        "rerank_score": candidate.rerank_score,
                    }
                    for candidate in candidates
                ],
                "candidates": [
                    {
                        "chunk_id": candidate.chunk_id,
                        "document_id": candidate.document_id,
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
            reranker_degraded=degraded,
            debug=debug_payload,
            context_max_tokens=int(profile.generation_config.get("context_max_tokens", 6000)),
        )
        if self._trace_recorder:
            await self._trace_recorder.record(
                request_id=request_id,
                indexes=indexes,
                status=status,
                candidates=candidates,
                reranker_degraded=degraded,
                timings_ms=timings_ms,
                debug_payload=debug_payload,
            )
        return result


def _build_filters(
    indexes: list[ActiveKnowledgeBaseIndex], metadata_filter: dict[str, Any]
) -> dict[str, Any]:
    document_version_keys = [
        key for index in indexes for key in index.active_document_version_keys
    ]
    claim_keys: list[str] = []
    legacy_version_keys: list[str] = []
    for index in indexes:
        for version_key in index.active_document_version_keys:
            claim_token = index.active_document_claim_tokens.get(version_key)
            if claim_token:
                claim_keys.append(f"{version_key}:{claim_token}")
            else:
                legacy_version_keys.append(version_key)
    visibility_conditions: list[dict[str, Any]] = []
    if claim_keys:
        visibility_conditions.append(
            {
                "field": "meta.document_claim_key",
                "operator": "in",
                "value": claim_keys,
            }
        )
    if legacy_version_keys:
        visibility_conditions.append(
            {
                "field": "meta.document_version_key",
                "operator": "in",
                "value": legacy_version_keys,
            }
        )
    if not visibility_conditions:
        visibility_conditions.append(
            {
                "field": "meta.document_claim_key",
                "operator": "in",
                "value": ["__no_active_document__"],
            }
        )
    conditions: list[dict[str, Any]] = [
        {
            "field": "meta.knowledge_base_id",
            "operator": "in",
            "value": [index.knowledge_base_id for index in indexes],
        },
        {
            "field": "meta.document_version_key",
            "operator": "in",
            "value": document_version_keys or ["__no_active_document__"],
        },
        {
            "operator": "OR",
            "conditions": visibility_conditions,
        },
        {
            "operator": "OR",
            "conditions": [
                {
                    "operator": "AND",
                    "conditions": [
                        {
                            "field": "meta.knowledge_base_id",
                            "operator": "==",
                            "value": index.knowledge_base_id,
                        },
                        {
                            "field": "meta.knowledge_base_index_version",
                            "operator": "==",
                            "value": index.index_version,
                        },
                    ],
                }
                for index in indexes
            ],
        },
    ]
    conditions.extend(
        {"field": f"meta.{key}", "operator": "==", "value": value}
        for key, value in metadata_filter.items()
    )
    return {"operator": "AND", "conditions": conditions}


def _to_candidate(document: Document, *, reranker_applied: bool) -> RetrievalCandidate:
    vector_score = document.meta.get("vector_score", document.score)
    return RetrievalCandidate(
        chunk_id=document.id,
        document_id=str(document.meta["document_id"]),
        content=document.content or "",
        metadata=dict(document.meta),
        vector_score=float(vector_score or 0.0),
        rerank_score=float(document.score) if reranker_applied and document.score is not None else None,
    )


def _assert_compatible(indexes: list[ActiveKnowledgeBaseIndex]) -> None:
    profiles = {(index.rag_profile_id, index.rag_profile_version) for index in indexes}
    aliases = {index.embedding_model_alias for index in indexes}
    dimensions = {index.embedding_dimension for index in indexes}
    if len(profiles) != 1 or len(aliases) != 1 or len(dimensions) != 1 or None in dimensions:
        raise IncompatibleKnowledgeBaseIndexesError(
            "联合检索要求相同的 RAG Profile、Embedding 模型别名和维度"
        )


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
