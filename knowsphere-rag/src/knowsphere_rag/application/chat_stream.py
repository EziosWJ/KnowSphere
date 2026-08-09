"""问答 SSE 事件编排，复用检索与请求级引用语义。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from knowsphere_rag.application.chat import _build_context, _validate_citations
from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.domain.chat import Citation
from knowsphere_rag.infrastructure.model_clients import ModelClientError


class ChatStreamPort(Protocol):
    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]: ...


class ChatStreamService:
    def __init__(self, retrieval: RetrievalService, chat: ChatStreamPort, *, insufficient_answer: str) -> None:
        self._retrieval = retrieval
        self._chat = chat
        self._insufficient_answer = insufficient_answer

    async def events(
        self,
        *,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        yield "status", {"request_id": request_id, "stage": "retrieval"}
        retrieved = await self._retrieval.retrieve(
            query=query,
            knowledge_base_ids=knowledge_base_ids,
            metadata_filter=metadata_filter,
            debug=debug,
            request_id=request_id,
        )
        yield "retrieval", {
            "request_id": request_id,
            "candidates": [
                {"chunk_id": item.chunk_id, "document_id": item.document_id, "vector_score": item.vector_score}
                for item in retrieved.candidates
            ],
            **({"debug": retrieved.debug} if debug and retrieved.debug else {}),
        }
        yield "rerank", {
            "request_id": request_id,
            "degraded": retrieved.reranker_degraded,
            "candidates": [
                {"chunk_id": item.chunk_id, "rerank_score": item.rerank_score}
                for item in retrieved.candidates
            ],
        }
        if retrieved.status == "insufficient":
            yield "citation", {"request_id": request_id, "citations": []}
            yield "token", {"request_id": request_id, "token": self._insufficient_answer}
            yield "done", {
                "request_id": request_id,
                "citations": [],
                "usage": {},
                "timings_ms": {},
                "finish_reason": "insufficient_evidence",
            }
            return
        context, candidates = _build_context(retrieved.candidates, retrieved.context_max_tokens)
        evidence = _evidence(candidates)
        yield "citation", {"request_id": request_id, "citations": evidence}
        messages = [
            {
                "role": "system",
                "content": "仅根据以下证据回答，事实性结论必须使用 [cN] 引用。\n\n" + context,
            },
            {"role": "user", "content": query},
        ]
        answer_parts: list[str] = []
        async for token in self._chat.stream(messages):
            answer_parts.append(token)
            yield "token", {"request_id": request_id, "token": token}
        _, citations, invalid_ids = _validate_citations("".join(answer_parts), candidates)
        yield "done", {
            "request_id": request_id,
            "citations": [citation.__dict__ for citation in citations],
            "usage": {},
            "timings_ms": {},
            "finish_reason": "stop",
            "invalid_citation_ids": invalid_ids,
        }


def _evidence(candidates: list[Any]) -> list[dict[str, Any]]:
    return [
        Citation(
            citation_id=f"c{index}",
            document_id=candidate.document_id,
            chunk_id=candidate.chunk_id,
            page=candidate.metadata.get("page") if isinstance(candidate.metadata.get("page"), int) else None,
            title=candidate.metadata.get("title") if isinstance(candidate.metadata.get("title"), str) else None,
        ).__dict__
        for index, candidate in enumerate(candidates, start=1)
    ]
