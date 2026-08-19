from __future__ import annotations

import httpx
import pytest
from haystack import Document

from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    KnowledgeBaseIndexesUnavailableError,
    RetrievalService,
)
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.domain.retrieval import ActiveKnowledgeBaseIndex
from knowsphere_rag.main import create_app


class _Repository:
    def __init__(self, indexes: list[ActiveKnowledgeBaseIndex]) -> None:
        self.indexes = indexes

    async def active_indexes(self, knowledge_base_ids: list[str]) -> list[ActiveKnowledgeBaseIndex]:
        return self.indexes


class _Pipeline:
    def __init__(
        self,
        documents: list[Document],
        *,
        degraded: bool = False,
        rewrite_reason: str = "disabled",
    ) -> None:
        self.documents = documents
        self.degraded = degraded
        self.rewrite_reason = rewrite_reason
        self.data = None

    async def run_async(self, *, data, include_outputs_from):
        self.data = data
        return {
            "query_rewrite": {
                "query": data["query_rewrite"]["query"],
                "fallback_reason": self.rewrite_reason,
            },
            "query_embedder": {"embedding": [0.1, 0.2, 0.3]},
            "retriever": {"documents": self.documents},
            "score_filter": {"documents": self.documents},
            "reranker": {"documents": self.documents, "degraded": self.degraded},
        }


class _Pipelines:
    def __init__(self, pipeline: _Pipeline) -> None:
        self.pipeline = pipeline

    def retrieval_pipeline(self, profile_id: str, profile_version: int) -> _Pipeline:
        return self.pipeline


class _TraceRecorder:
    def __init__(self) -> None:
        self.records = []

    async def record(self, **kwargs) -> None:
        self.records.append(kwargs)


def _index(
    *,
    knowledge_base_id: str = "kb_one",
    embedding_model_alias: str = "default",
    embedding_dimension: int | None = 3,
    profile_id: str = "profile_default",
    active_document_version_keys: tuple[str, ...] = ("doc_a:1", "doc_b:1"),
    active_document_claim_tokens: dict[str, str] | None = None,
    **config,
) -> ActiveKnowledgeBaseIndex:
    return ActiveKnowledgeBaseIndex(
        knowledge_base_id=knowledge_base_id,
        index_version=1,
        embedding_model_alias=embedding_model_alias,
        embedding_dimension=embedding_dimension,
        rag_profile_id=profile_id,
        rag_profile_version=1,
        retrieval_config={"top_k": 5, "reranker_enabled": True, **config},
        generation_config={"context_max_tokens": 6000},
        active_document_version_keys=active_document_version_keys,
        active_document_claim_tokens=active_document_claim_tokens or {},
    )


def _documents() -> list[Document]:
    return [
        Document(
            id="chunk_b",
            content="second",
            meta={"document_id": "doc_b", "city": "A", "vector_score": 0.6},
            score=0.9,
        ),
        Document(
            id="chunk_a",
            content="first",
            meta={"document_id": "doc_a", "city": "A", "vector_score": 0.7},
            score=0.4,
        ),
    ]


async def test_retrieval_maps_pipeline_results_and_builds_activity_filters() -> None:
    pipeline = _Pipeline(_documents())
    result = await RetrievalService(_Repository([_index()]), _Pipelines(pipeline)).retrieve(
        query="测试检索", knowledge_base_ids=["kb_one"], metadata_filter={"city": "A"}, debug=True
    )

    assert result.status == "sufficient"
    assert [candidate.chunk_id for candidate in result.candidates] == ["chunk_b", "chunk_a"]
    assert result.debug and result.debug["candidates"][0]["rerank_score"] == 0.9
    filters = pipeline.data["retriever"]["filters"]
    assert any(
        condition.get("field") == "meta.document_version_key"
        for condition in filters["conditions"]
    )
    assert any(
        condition.get("field") == "meta.city" for condition in filters["conditions"]
    )


async def test_retrieval_requires_published_claim_token_for_active_version() -> None:
    pipeline = _Pipeline(_documents())
    await RetrievalService(
        _Repository(
            [
                _index(
                    active_document_claim_tokens={"doc_a:1": "claim-new"},
                )
            ]
        ),
        _Pipelines(pipeline),
    ).retrieve(query="测试检索", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False)

    filters = pipeline.data["retriever"]["filters"]
    visibility = next(
        condition
        for condition in filters["conditions"]
        if condition.get("operator") == "OR"
        and any(
            nested.get("field") == "meta.document_claim_key"
            for nested in condition["conditions"]
        )
    )
    assert {
        "field": "meta.document_claim_key",
        "operator": "in",
        "value": ["doc_a:1:claim-new"],
    } in visibility["conditions"]
    assert {
        "field": "meta.document_version_key",
        "operator": "in",
        "value": ["doc_a:1"],
    } not in visibility["conditions"]


async def test_reranker_failure_degrades_when_profile_allows_it() -> None:
    pipeline = _Pipeline(
        [
            Document(id="chunk_a", content="first", meta={"document_id": "doc_a"}, score=0.7)
        ],
        degraded=True,
    )
    result = await RetrievalService(_Repository([_index()]), _Pipelines(pipeline)).retrieve(
        query="测试", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.reranker_degraded
    assert result.candidates[0].rerank_score is None


async def test_no_candidate_returns_insufficient() -> None:
    result = await RetrievalService(
        _Repository([_index()]), _Pipelines(_Pipeline([]))
    ).retrieve(query="测试", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False)
    assert result.status == "insufficient"


async def test_joint_retrieval_rejects_different_profiles() -> None:
    repository = _Repository(
        [_index(), _index(knowledge_base_id="kb_two", profile_id="profile_other")]
    )
    with pytest.raises(IncompatibleKnowledgeBaseIndexesError):
        await RetrievalService(repository, _Pipelines(_Pipeline([]))).retrieve(
            query="测试", knowledge_base_ids=["kb_one", "kb_two"], metadata_filter={}, debug=False
        )


async def test_joint_retrieval_rejects_every_empty_or_missing_knowledge_base() -> None:
    repository = _Repository(
        [_index(), _index(knowledge_base_id="kb_empty", active_document_version_keys=())]
    )

    with pytest.raises(KnowledgeBaseIndexesUnavailableError) as caught:
        await RetrievalService(repository, _Pipelines(_Pipeline([]))).retrieve(
            query="测试",
            knowledge_base_ids=["kb_one", "kb_empty", "kb_missing"],
            metadata_filter={},
            debug=False,
        )

    assert caught.value.knowledge_base_ids == ["kb_empty", "kb_missing"]


async def test_rewrite_fallback_is_traced_only_when_debug_enabled() -> None:
    trace = _TraceRecorder()
    result = await RetrievalService(
        _Repository([_index(query_rewrite_enabled=True)]),
        _Pipelines(_Pipeline(_documents(), rewrite_reason="rewriter_unavailable")),
        trace_recorder=trace,
    ).retrieve(
        query="原始问题", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=True, request_id="req_test"
    )

    assert result.debug and result.debug["query_rewrite"]["fallback_reason"] == "rewriter_unavailable"
    assert trace.records[0]["debug_payload"] == result.debug


async def test_retrieval_api_enforces_auth_and_returns_contract() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.retrieval_service = RetrievalService(
        _Repository([_index()]), _Pipelines(_Pipeline(_documents()))
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        unauthorized = await client.post("/v1/retrieval", json={})
        response = await client.post(
            "/v1/retrieval",
            headers={"X-API-Key": "test-key"},
            json={"query": "测试", "knowledge_base_ids": ["kb_one"], "metadata_filter": {"city": "A"}},
        )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.json()["candidates"][0]["chunk_id"] == "chunk_b"
