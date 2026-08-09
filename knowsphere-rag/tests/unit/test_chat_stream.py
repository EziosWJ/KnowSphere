from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import httpx

from knowsphere_rag.application.chat_stream import ChatStreamService
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.model_clients import ModelClientError
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app
from knowsphere_rag.api.chat import ChatRequest
from knowsphere_rag.api.chat_stream import _event_source


class _Retrieval:
    def __init__(self, result: RetrievalResult) -> None:
        self.result = result

    async def retrieve(self, **kwargs) -> RetrievalResult:
        return self.result


class _Stream:
    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        yield "答案"
        yield "。[c1]"


class _FailingStream:
    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        raise ModelClientError("chat", "offline")
        yield ""


def _result(status: str = "sufficient", *, reranker_degraded: bool = False) -> RetrievalResult:
    return RetrievalResult(
        status=status,
        candidates=[RetrievalCandidate("chunk_a", "doc_a", "证据内容", {"page": 1}, 0.9)]
        if status == "sufficient" else [],
        reranker_degraded=reranker_degraded,
        debug=None,
        context_max_tokens=100,
    )


async def _events(service: ChatStreamService) -> list[tuple[str, dict]]:
    return [event async for event in service.events(
        request_id="req_test", query="问题", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )]


async def test_stream_events_have_fixed_normal_order_and_citation_before_token() -> None:
    events = await _events(ChatStreamService(_Retrieval(_result()), _Stream(), insufficient_answer="资料不足"))

    assert [name for name, _ in events] == ["status", "retrieval", "rerank", "citation", "token", "token", "done"]
    assert events[3][1]["citations"][0]["chunk_id"] == "chunk_a"
    assert events[-1][1]["citations"][0]["citation_id"] == "c1"


async def test_insufficient_stream_never_invokes_model() -> None:
    events = await _events(ChatStreamService(_Retrieval(_result("insufficient")), _FailingStream(), insufficient_answer="资料不足"))

    assert [name for name, _ in events] == ["status", "retrieval", "rerank", "citation", "token", "done"]
    assert events[-1][1]["finish_reason"] == "insufficient_evidence"


async def test_stream_exposes_reranker_degradation_before_citations() -> None:
    events = await _events(
        ChatStreamService(_Retrieval(_result(reranker_degraded=True)), _Stream(), insufficient_answer="资料不足")
    )

    assert events[2] == ("rerank", {"request_id": "req_test", "degraded": True,
                                     "candidates": [{"chunk_id": "chunk_a", "rerank_score": None}]})
    assert events[3][0] == "citation"


async def test_model_failure_stops_before_done() -> None:
    service = ChatStreamService(_Retrieval(_result()), _FailingStream(), insufficient_answer="资料不足")
    with pytest.raises(ModelClientError):
        await _events(service)


async def test_sse_api_emits_heartbeat_and_terminal_error_without_done() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_stream_service = ChatStreamService(
        _Retrieval(_result()), _FailingStream(), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/stream",
            headers={"X-API-Key": "test-key"},
            json={"query": "问题", "knowledge_base_ids": ["kb_one"]},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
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


async def test_client_disconnect_stops_token_output_and_closes_downstream_stream() -> None:
    request = _Request()
    service = _CancelableService()
    body = ChatRequest(query="问题", knowledge_base_ids=["kb_one"])
    chunks = [chunk async for chunk in _event_source(request, body, service)]

    assert chunks == [": heartbeat\n\n", "event: status\ndata: {\"request_id\": \"req_test\"}\n\n"]
    assert service.closed
