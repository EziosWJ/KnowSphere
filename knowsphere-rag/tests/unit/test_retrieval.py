from __future__ import annotations

import pytest
import httpx

from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    RetrievalService,
)
from knowsphere_rag.domain.retrieval import ActiveKnowledgeBaseIndex, RetrievalCandidate
from knowsphere_rag.infrastructure.model_clients import ModelClientError, RerankResult
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app


class _Repository:
    def __init__(self, indexes: list[ActiveKnowledgeBaseIndex], candidates: list[RetrievalCandidate]) -> None:
        self.indexes = indexes
        self.candidates = candidates
        self.filters = None

    async def active_indexes(self, knowledge_base_ids: list[str]) -> list[ActiveKnowledgeBaseIndex]:
        return self.indexes

    async def search(self, *, indexes, query_vector, metadata_filter, limit):
        self.filters = metadata_filter
        return self.candidates[:limit]


class _Embedding:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3]]


class _Reranker:
    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        return [RerankResult(index=1, score=0.9), RerankResult(index=0, score=0.4)]


class _UnavailableReranker:
    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        raise ModelClientError("rerank", "offline")


class _UnavailableRewriter:
    async def rewrite(self, query: str) -> str:
        raise ModelClientError("rewrite", "offline")


class _TraceRecorder:
    def __init__(self) -> None:
        self.records = []

    async def record(self, **kwargs) -> None:
        self.records.append(kwargs)


def _index(
    *, embedding_model_alias: str = "default", embedding_dimension: int | None = 3, **config
) -> ActiveKnowledgeBaseIndex:
    return ActiveKnowledgeBaseIndex(
        knowledge_base_id="kb_one", index_version=1, embedding_model_alias=embedding_model_alias,
        embedding_dimension=embedding_dimension, rag_profile_id="profile_default", rag_profile_version=1,
        retrieval_config={"top_k": 5, **config}, generation_config={"context_max_tokens": 6000},
    )


def _candidates() -> list[RetrievalCandidate]:
    return [
        RetrievalCandidate("chunk_a", "doc_a", "first", {"city": "A"}, 0.7),
        RetrievalCandidate("chunk_b", "doc_b", "second", {"city": "A"}, 0.6),
    ]


async def test_retrieval_filters_scores_and_exposes_redacted_debug_trace() -> None:
    repository = _Repository([_index()], _candidates())
    result = await RetrievalService(repository, _Embedding(), _Reranker()).retrieve(
        query="测试检索", knowledge_base_ids=["kb_one"], metadata_filter={"city": "A"}, debug=True
    )

    assert result.status == "sufficient"
    assert [candidate.chunk_id for candidate in result.candidates] == ["chunk_b", "chunk_a"]
    assert repository.filters == {"city": "A"}
    assert result.debug and result.debug["candidates"][0]["rerank_score"] == 0.9


async def test_reranker_failure_degrades_when_profile_allows_it() -> None:
    result = await RetrievalService(
        _Repository([_index()], _candidates()), _Embedding(), _UnavailableReranker()
    ).retrieve(query="测试", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False)

    assert result.status == "sufficient"
    assert result.reranker_degraded
    assert all(candidate.rerank_score is None for candidate in result.candidates)


async def test_no_candidate_returns_insufficient_without_rerank() -> None:
    result = await RetrievalService(_Repository([_index()], []), _Embedding()).retrieve(
        query="测试", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )
    assert result.status == "insufficient"
    assert not result.candidates


async def test_joint_retrieval_rejects_incompatible_active_indexes() -> None:
    repository = _Repository([_index(), _index(embedding_model_alias="other")], _candidates())
    with pytest.raises(IncompatibleKnowledgeBaseIndexesError):
        await RetrievalService(repository, _Embedding()).retrieve(
            query="测试", knowledge_base_ids=["kb_one", "kb_two"], metadata_filter={}, debug=False
        )


async def test_rewrite_failure_falls_back_and_debug_trace_is_only_explicit() -> None:
    trace = _TraceRecorder()
    result = await RetrievalService(
        _Repository([_index(query_rewrite_enabled=True)], _candidates()),
        _Embedding(),
        query_rewriter=_UnavailableRewriter(),
        trace_recorder=trace,
    ).retrieve(
        query="原始问题", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=True, request_id="req_test"
    )

    assert result.debug and result.debug["query_rewrite"]["fallback_reason"] == "rewriter_unavailable"
    assert trace.records[0]["request_id"] == "req_test"
    assert trace.records[0]["debug_payload"] == result.debug


async def test_retrieval_api_enforces_auth_and_returns_contract() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.retrieval_service = RetrievalService(_Repository([_index()], _candidates()), _Embedding())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        unauthorized = await client.post("/v1/retrieval", json={})
        response = await client.post(
            "/v1/retrieval",
            headers={"X-API-Key": "test-key"},
            json={"query": "测试", "knowledge_base_ids": ["kb_one"], "metadata_filter": {"city": "A"}},
        )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.json()["status"] == "sufficient"
    assert response.json()["candidates"][0]["chunk_id"] == "chunk_a"
