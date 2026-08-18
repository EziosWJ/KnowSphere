from __future__ import annotations

import httpx
import pytest
from haystack.dataclasses import ChatMessage, StreamingChunk

from knowsphere_rag.api.chat import ChatRequest
from knowsphere_rag.api.chat_stream import _event_source
from knowsphere_rag.application.chat_stream import ChatStreamService
from knowsphere_rag.bootstrap.config import (
    DatabaseSettings,
    ModelEndpointSettings,
    ModelSettings,
    SecuritySettings,
    Settings,
)
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.infrastructure.model_clients import ModelClientError
from knowsphere_rag.main import create_app
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


class _Retrieval:
    def __init__(self, result: RetrievalResult) -> None:
        self.result = result

    async def retrieve(self, **kwargs) -> RetrievalResult:
        return self.result


def _result(status: str = "sufficient", *, reranker_degraded: bool = False) -> RetrievalResult:
    return RetrievalResult(
        status=status,
        candidates=[RetrievalCandidate("chunk_a", "doc_a", "证据内容", {"page": 1}, 0.9)]
        if status == "sufficient" else [],
        reranker_degraded=reranker_degraded,
        debug=None,
        context_max_tokens=100,
    )


class _StreamingGenerator:
    def __init__(self, failing: bool) -> None:
        self.failing = failing

    async def run_async(self, messages, streaming_callback=None):
        if self.failing:
            raise RuntimeError("offline")
        for content in ["答案", "。[c1]"]:
            if streaming_callback:
                await streaming_callback(StreamingChunk(content=content))
        return {"replies": [ChatMessage.from_assistant("答案。[c1]")]}


def _stream_factory(*, failing: bool = False) -> HaystackPipelineFactory:

    models = ModelSettings(
        chat=ModelEndpointSettings(base_url="http://model", model="local-chat", max_retries=0)
    )
    factory = HaystackPipelineFactory(create_haystack_document_store(DatabaseSettings()), models)
    original_build = factory._build_answer

    def build(retrieval):
        pipeline = original_build(retrieval)
        pipeline.get_component("answer_generator")._generator = _StreamingGenerator(failing)
        return pipeline

    factory._build_answer = build
    return factory


async def _events(service: ChatStreamService) -> list[tuple[str, dict]]:
    return [
        event
        async for event in service.events(
            request_id="req_test",
            query="问题",
            knowledge_base_ids=["kb_one"],
            metadata_filter={},
            debug=False,
        )
    ]


async def test_stream_events_have_fixed_order_and_citation_before_token() -> None:
    events = await _events(
        ChatStreamService(_Retrieval(_result()), _stream_factory(), insufficient_answer="资料不足")
    )

    assert [name for name, _ in events] == [
        "status", "retrieval", "rerank", "citation", "token", "token", "done"
    ]
    assert events[3][1]["citations"][0]["chunk_id"] == "chunk_a"
    assert events[-1][1]["citations"][0]["citation_id"] == "c1"


async def test_insufficient_stream_never_invokes_model() -> None:
    events = await _events(
        ChatStreamService(
            _Retrieval(_result("insufficient")),
            _stream_factory(failing=True),
            insufficient_answer="资料不足",
        )
    )

    assert [name for name, _ in events] == [
        "status", "retrieval", "rerank", "citation", "token", "done"
    ]
    assert events[-1][1]["finish_reason"] == "insufficient_evidence"


async def test_stream_exposes_reranker_degradation_before_citations() -> None:
    events = await _events(
        ChatStreamService(
            _Retrieval(_result(reranker_degraded=True)),
            _stream_factory(),
            insufficient_answer="资料不足",
        )
    )
    assert events[2][1]["degraded"] is True
    assert events[3][0] == "citation"


async def test_model_failure_stops_before_done() -> None:
    service = ChatStreamService(
        _Retrieval(_result()), _stream_factory(failing=True), insufficient_answer="资料不足"
    )
    with pytest.raises(ModelClientError):
        await _events(service)


async def test_sse_api_emits_heartbeat_and_terminal_error_without_done() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_stream_service = ChatStreamService(
        _Retrieval(_result()), _stream_factory(failing=True), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/stream",
            headers={"X-API-Key": "test-key"},
            json={"query": "问题", "knowledge_base_ids": ["kb_one"]},
        )

    assert response.text.startswith(": heartbeat\n\n")
    assert "event: error" in response.text
    assert "event: done" not in response.text


class _Request:
    class _State:
        request_id = "req_test"

    state = _State()

    def __init__(self) -> None:
        self._checks = 0

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks >= 2


class _CancelableService:
    def __init__(self) -> None:
        self.closed = False

    async def events(self, **kwargs):
        try:
            yield "status", {"request_id": "req_test"}
            yield "token", {"request_id": "req_test", "token": "不应发送"}
        finally:
            self.closed = True


async def test_client_disconnect_stops_output_and_closes_pipeline() -> None:
    request = _Request()
    service = _CancelableService()
    body = ChatRequest(query="问题", knowledge_base_ids=["kb_one"])
    chunks = [chunk async for chunk in _event_source(request, body, service)]

    assert chunks == [": heartbeat\n\n", "event: status\ndata: {\"request_id\": \"req_test\"}\n\n"]
    assert service.closed
