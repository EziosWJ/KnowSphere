from __future__ import annotations

import httpx
from haystack.dataclasses import ChatMessage

from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    KnowledgeBaseIndexesUnavailableError,
)
from knowsphere_rag.bootstrap.config import (
    DatabaseSettings,
    ModelEndpointSettings,
    ModelSettings,
    SecuritySettings,
    Settings,
)
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.main import create_app
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


class _Retrieval:
    def __init__(self, result: RetrievalResult) -> None:
        self.result = result

    async def retrieve(self, **kwargs) -> RetrievalResult:
        return self.result


def _result(*, status: str = "sufficient", budget: int = 6000, reranker_degraded: bool = False) -> RetrievalResult:
    return RetrievalResult(
        status=status,
        candidates=[
            RetrievalCandidate("chunk_a", "doc_a", "办理材料。", {"page": 2, "title": "办理指南"}, 0.9),
            RetrievalCandidate("chunk_b", "doc_b", "补充材料。", {}, 0.8),
        ] if status == "sufficient" else [],
        reranker_degraded=reranker_degraded,
        debug=None,
        context_max_tokens=budget,
    )


class _Generator:
    def __init__(self, answer: str, calls: list, *, failing: bool) -> None:
        self.answer = answer
        self.calls = calls
        self.failing = failing

    async def run_async(self, messages, streaming_callback=None):
        self.calls.append(messages)
        if self.failing:
            raise RuntimeError("offline")
        return {
            "replies": [
                ChatMessage.from_assistant(
                    self.answer, meta={"usage": {"total_tokens": 12}}
                )
            ]
        }


def _factory(answer: str, calls: list, *, status_code: int = 200) -> HaystackPipelineFactory:

    models = ModelSettings(
        chat=ModelEndpointSettings(base_url="http://model", model="local-chat", max_retries=0)
    )
    factory = HaystackPipelineFactory(create_haystack_document_store(DatabaseSettings()), models)
    original_build = factory._build_answer

    def build(retrieval):
        built = original_build(retrieval)
        built.get_component("answer_generator")._generator = _Generator(
            answer, calls, failing=status_code != 200
        )
        return built

    factory._build_answer = build
    return factory


async def test_chat_returns_only_valid_request_local_citations() -> None:
    calls: list[dict] = []
    service = ChatService(
        _Retrieval(_result()),
        _factory("请准备办理材料。[c1] 无效来源 [c99]", calls),
        insufficient_answer="资料不足",
    )
    result = await service.answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.answer == "请准备办理材料。[c1] 无效来源 "
    assert [(item.citation_id, item.document_id, item.page) for item in result.citations] == [
        ("c1", "doc_a", 2)
    ]
    assert result.invalid_citation_ids == ["c99"]
    assert result.reranker_degraded is False
    assert "[c1]" in calls[0][0].text


async def test_insufficient_evidence_never_calls_chat_model() -> None:
    calls: list[dict] = []
    result = await ChatService(
        _Retrieval(_result(status="insufficient")),
        _factory("不应调用", calls),
        insufficient_answer="资料不足",
    ).answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.status == "insufficient"
    assert result.answer == "资料不足"
    assert calls == []


async def test_context_budget_keeps_complete_chunks_only() -> None:
    calls: list[dict] = []
    result = await ChatService(
        _Retrieval(_result(budget=4)),
        _factory("答案 [c1]", calls),
        insufficient_answer="资料不足",
    ).answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.citations == []
    assert "[c1]" not in calls[0][0].text


async def test_chat_preserves_reranker_degradation_in_non_streaming_result() -> None:
    result = await ChatService(
        _Retrieval(_result(reranker_degraded=True)),
        _factory("答案 [c1]", []),
        insufficient_answer="资料不足",
    ).answer(
        request_id="req_degraded", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.reranker_degraded is True


class _IncompatibleRetrieval:
    async def retrieve(self, **kwargs):
        raise IncompatibleKnowledgeBaseIndexesError("联合检索要求相同的 RAG Profile、Embedding 模型别名和维度")


class _UnavailableRetrieval:
    async def retrieve(self, **kwargs):
        raise KnowledgeBaseIndexesUnavailableError(["kb_empty"])


async def test_chat_api_contract_and_model_failure() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_service = ChatService(
        _Retrieval(_result()), _factory("请准备办理材料。[c1]", []), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_chat_api"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_one"]},
        )
        app.state.chat_service = ChatService(
            _Retrieval(_result()),
            _factory("", [], status_code=503),
            insufficient_answer="资料不足",
        )
        unavailable = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_model_failure"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_one"]},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_chat_api"
    assert response.json()["request_id"] == "req_chat_api"
    assert response.json()["reranker_degraded"] is False
    assert response.json()["citations"][0]["document_id"] == "doc_a"
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["stage"] == "chat"
    assert unavailable.headers["X-Request-ID"] == "req_model_failure"


async def test_chat_api_rejects_missing_internal_key_with_request_id_error_contract() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat",
            headers={"X-Request-ID": "req_unauthorized"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_one"]},
        )

    assert response.status_code == 401
    assert response.headers["X-Request-ID"] == "req_unauthorized"
    assert response.json() == {
        "request_id": "req_unauthorized",
        "error": {
            "code": "UNAUTHORIZED",
            "message": "无效的 API Key",
            "stage": "authentication",
            "details": {},
            "retryable": False,
        },
    }


async def test_chat_api_preserves_incompatible_index_error_contract() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_service = ChatService(
        _IncompatibleRetrieval(), _factory("不应生成", []), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_incompatible"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_a", "kb_b"]},
        )

    assert response.status_code == 422
    assert response.headers["X-Request-ID"] == "req_incompatible"
    assert response.json()["request_id"] == "req_incompatible"
    assert response.json()["error"] == {
        "code": "INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES",
        "message": "联合检索要求相同的 RAG Profile、Embedding 模型别名和维度",
        "stage": "retrieval",
        "details": {"knowledge_base_ids": ["kb_a", "kb_b"]},
        "retryable": False,
    }


async def test_chat_api_reports_every_unavailable_knowledge_base() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_service = ChatService(
        _UnavailableRetrieval(), _factory("不应生成", []), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_unavailable"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_ready", "kb_empty"]},
        )

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "KNOWLEDGE_BASE_INDEXES_UNAVAILABLE",
        "message": "知识库不存在、未启用或没有可检索的活动文档",
        "stage": "retrieval",
        "details": {"knowledge_base_ids": ["kb_empty"]},
        "retryable": False,
    }
