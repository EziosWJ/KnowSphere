"""非流式内部问答 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError, ApiErrorEnvelope
from knowsphere_rag.application.deadline import RequestBudget, RequestBudgetExceeded
from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    KnowledgeBaseIndexesUnavailableError,
)
from knowsphere_rag.infrastructure.model_clients import ModelClientError


router = APIRouter(prefix="/v1/chat", tags=["chat"], dependencies=[Depends(require_internal_api_key)])


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4_000)
    knowledge_base_ids: list[str] = Field(min_length=1, max_length=10)
    metadata_filter: dict[str, Any] = Field(default_factory=dict)
    debug: bool = False


class CitationResponse(BaseModel):
    citation_id: str
    document_id: str
    chunk_id: str
    page: int | None
    title: str | None


class ChatResponse(BaseModel):
    request_id: str
    status: str
    answer: str
    citations: list[CitationResponse]
    reranker_degraded: bool
    usage: dict[str, Any]
    timings_ms: dict[str, float]
    finish_reason: str
    invalid_citation_ids: list[str]


async def _service(request: Request) -> ChatService:
    return request.app.state.chat_service


_REQUEST_ID_HEADER = {
    "X-Request-ID": {
        "description": "跨服务请求 ID",
        "schema": {"type": "string"},
    }
}


@router.post(
    "",
    response_model=ChatResponse,
    responses={
        200: {"headers": _REQUEST_ID_HEADER},
        401: {"model": ApiErrorEnvelope, "headers": _REQUEST_ID_HEADER},
        422: {"model": ApiErrorEnvelope, "headers": _REQUEST_ID_HEADER},
        503: {"model": ApiErrorEnvelope, "headers": _REQUEST_ID_HEADER},
    },
)
async def chat(body: ChatRequest, request: Request, service: ChatService = Depends(_service)) -> ChatResponse:
    settings = request.app.state.settings
    budget = RequestBudget.from_headers(
        request.headers,
        configured_budget_seconds=settings.request.budget_seconds,
        cleanup_margin_seconds=settings.request.cleanup_margin_seconds,
    )
    try:
        result = await service.answer(
            request_id=request.state.request_id,
            query=body.query,
            knowledge_base_ids=body.knowledge_base_ids,
            metadata_filter=body.metadata_filter,
            # The product trial is a non-debug diagnostic. Keep the internal
            # request schema compatible, but never enable debug through it.
            debug=False,
            deadline=budget.deadline,
        )
    except RequestBudgetExceeded as exc:
        raise ApiError(
            status_code=504,
            code="TRIAL_REQUEST_TIMEOUT",
            message="知识库试问超时",
            stage=exc.stage,
            retryable=True,
        ) from exc
    except ModelClientError as exc:
        raise ApiError(
            status_code=503,
            code=exc.code,
            message=str(exc),
            stage=exc.stage,
            retryable=exc.retryable,
        ) from exc
    except IncompatibleKnowledgeBaseIndexesError as exc:
        raise ApiError(
            status_code=422,
            code="INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES",
            message=str(exc),
            stage="retrieval",
            details={"knowledge_base_ids": body.knowledge_base_ids},
        ) from exc
    except KnowledgeBaseIndexesUnavailableError as exc:
        raise ApiError(
            status_code=422,
            code="KNOWLEDGE_BASE_INDEXES_UNAVAILABLE",
            message=str(exc),
            stage="retrieval",
            details={"knowledge_base_ids": exc.knowledge_base_ids},
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return ChatResponse(
        request_id=result.request_id,
        status=result.status,
        answer=result.answer,
        citations=[CitationResponse(**citation.__dict__) for citation in result.citations],
        reranker_degraded=result.reranker_degraded,
        usage=result.usage,
        timings_ms=result.timings_ms,
        finish_reason=result.finish_reason,
        invalid_citation_ids=result.invalid_citation_ids,
    )
