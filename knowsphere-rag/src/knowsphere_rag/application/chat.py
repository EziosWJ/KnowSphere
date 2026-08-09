"""非流式问答：受限 Context、资料不足门与引用校验。"""

from __future__ import annotations

import re
import time
from typing import Any, Protocol

from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.domain.chat import ChatResult, Citation
from knowsphere_rag.domain.retrieval import RetrievalCandidate
from knowsphere_rag.infrastructure.model_clients import ModelClientError


class ChatPort(Protocol):
    async def complete(self, messages: list[dict[str, str]]) -> tuple[str, dict[str, Any]]: ...


class ChatService:
    def __init__(self, retrieval: RetrievalService, chat: ChatPort, *, insufficient_answer: str) -> None:
        self._retrieval = retrieval
        self._chat = chat
        self._insufficient_answer = insufficient_answer

    async def answer(
        self,
        *,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
    ) -> ChatResult:
        started = time.perf_counter()
        retrieved = await self._retrieval.retrieve(
            query=query,
            knowledge_base_ids=knowledge_base_ids,
            metadata_filter=metadata_filter,
            debug=debug,
            request_id=request_id,
        )
        if retrieved.status == "insufficient":
            return ChatResult(
                request_id=request_id,
                status="insufficient",
                answer=self._insufficient_answer,
                citations=[],
                usage={},
                timings_ms={"total": round((time.perf_counter() - started) * 1000, 2)},
                finish_reason="insufficient_evidence",
                invalid_citation_ids=[],
            )
        budget = retrieved.context_max_tokens
        context, candidates = _build_context(retrieved.candidates, budget)
        prompt = [
            {
                "role": "system",
                "content": (
                    "仅根据以下证据回答。每个事实性结论必须引用 [cN]；"
                    "不得引用未提供的编号，资料不足时明确说明。\n\n" + context
                ),
            },
            {"role": "user", "content": query},
        ]
        answer, usage = await self._chat.complete(prompt)
        validated_answer, citations, invalid_ids = _validate_citations(answer, candidates)
        return ChatResult(
            request_id=request_id,
            status="answered",
            answer=validated_answer,
            citations=citations,
            usage=usage,
            timings_ms={"total": round((time.perf_counter() - started) * 1000, 2)},
            finish_reason="stop",
            invalid_citation_ids=invalid_ids,
        )


def _build_context(candidates: list[RetrievalCandidate], budget: int) -> tuple[str, list[RetrievalCandidate]]:
    selected: list[RetrievalCandidate] = []
    parts: list[str] = []
    used = 0
    for candidate in candidates:
        cost = _token_count(candidate.content)
        if cost > budget - used:
            continue
        selected.append(candidate)
        citation_id = f"c{len(selected)}"
        parts.append(f"[{citation_id}]\n{candidate.content}")
        used += cost
    return "\n\n".join(parts), selected


def _validate_citations(answer: str, candidates: list[RetrievalCandidate]) -> tuple[str, list[Citation], list[str]]:
    valid = {f"c{index}": candidate for index, candidate in enumerate(candidates, start=1)}
    referenced = re.findall(r"\[(c\d+)\]", answer)
    invalid_ids = sorted({citation_id for citation_id in referenced if citation_id not in valid})
    cleaned_answer = re.sub(r"\[(c\d+)\]", lambda match: match.group(0) if match.group(1) in valid else "", answer)
    citations = [
        Citation(
            citation_id=citation_id,
            document_id=valid[citation_id].document_id,
            chunk_id=valid[citation_id].chunk_id,
            page=_positive_int(valid[citation_id].metadata.get("page")),
            title=_optional_text(valid[citation_id].metadata.get("title")),
        )
        for citation_id in dict.fromkeys(referenced)
        if citation_id in valid
    ]
    return cleaned_answer, citations, invalid_ids


def _token_count(value: str) -> int:
    return len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9_]+|[^\s]", value))


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
