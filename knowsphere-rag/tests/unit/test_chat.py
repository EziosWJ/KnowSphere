from __future__ import annotations

from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.model_clients import ModelClientError
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app
import httpx


class _Retrieval:
    def __init__(self, result: RetrievalResult) -> None:
        self.result = result

    async def retrieve(self, **kwargs) -> RetrievalResult:
        return self.result


class _Chat:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls: list[list[dict[str, str]]] = []

    async def complete(self, messages: list[dict[str, str]]):
        self.calls.append(messages)
        return self.answer, {"total_tokens": 12}


class _UnavailableChat:
    async def complete(self, messages: list[dict[str, str]]):
        raise ModelClientError("chat", "offline")


def _result(*, status: str = "sufficient", budget: int = 6000) -> RetrievalResult:
    return RetrievalResult(
        status=status,
        candidates=[
            RetrievalCandidate("chunk_a", "doc_a", "办理材料。", {"page": 2, "title": "办理指南"}, 0.9),
            RetrievalCandidate("chunk_b", "doc_b", "补充材料。", {}, 0.8),
        ] if status == "sufficient" else [],
        reranker_degraded=False,
        debug=None,
        context_max_tokens=budget,
    )


async def test_chat_returns_only_valid_request_local_citations() -> None:
    chat = _Chat("请准备办理材料。[c1] 无效来源 [c99]")
    result = await ChatService(_Retrieval(_result()), chat, insufficient_answer="资料不足").answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.status == "answered"
    assert result.answer == "请准备办理材料。[c1] 无效来源 "
    assert [(item.citation_id, item.document_id, item.page) for item in result.citations] == [
        ("c1", "doc_a", 2)
    ]
    assert result.invalid_citation_ids == ["c99"]
    assert "[c1]" in chat.calls[0][0]["content"]


async def test_insufficient_evidence_never_calls_chat_model() -> None:
    chat = _Chat("不应调用")
    result = await ChatService(_Retrieval(_result(status="insufficient")), chat, insufficient_answer="资料不足").answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.status == "insufficient"
    assert result.answer == "资料不足"
    assert chat.calls == []


async def test_context_budget_keeps_complete_chunks_only() -> None:
    chat = _Chat("答案 [c1]")
    result = await ChatService(_Retrieval(_result(budget=4)), chat, insufficient_answer="资料不足").answer(
        request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
    )

    assert result.citations == []
    assert "[c1]" not in chat.calls[0][0]["content"]


async def test_chat_model_failure_propagates_without_fabricating_answer() -> None:
    service = ChatService(_Retrieval(_result()), _UnavailableChat(), insufficient_answer="资料不足")
    try:
        await service.answer(
            request_id="req_test", query="怎么办", knowledge_base_ids=["kb_one"], metadata_filter={}, debug=False
        )
    except ModelClientError as error:
        assert error.stage == "chat"
    else:
        raise AssertionError("模型不可用时不应生成答案")


async def test_chat_api_contract_for_answer_and_model_failure() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.chat_service = ChatService(
        _Retrieval(_result()), _Chat("请准备办理材料。[c1]"), insufficient_answer="资料不足"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_one"]},
        )
        app.state.chat_service = ChatService(
            _Retrieval(_result()), _UnavailableChat(), insufficient_answer="资料不足"
        )
        unavailable = await client.post(
            "/v1/chat",
            headers={"X-API-Key": "test-key"},
            json={"query": "怎么办", "knowledge_base_ids": ["kb_one"]},
        )

    assert response.status_code == 200
    assert response.json()["request_id"].startswith("req_")
    assert response.json()["citations"][0]["document_id"] == "doc_a"
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["stage"] == "chat"
