"""非流式内部问答 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError
from knowsphere_rag.application.chat import ChatService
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
    usage: dict[str, Any]
    timings_ms: dict[str, float]
    finish_reason: str
    invalid_citation_ids: list[str]


async def _service(request: Request) -> ChatService:
    return request.app.state.chat_service


@router.post("", response_model=ChatResponse)
async def chat(body: ChatRequest, request: Request, service: ChatService = Depends(_service)) -> ChatResponse:
    try:
        result = await service.answer(
            request_id=request.state.request_id,
            query=body.query,
            knowledge_base_ids=body.knowledge_base_ids,
            metadata_filter=body.metadata_filter,
            debug=body.debug,
        )
    except ModelClientError as exc:
        raise ApiError(status_code=503, code="MODEL_UNAVAILABLE", message=str(exc), stage=exc.stage) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return ChatResponse(
        request_id=result.request_id,
        status=result.status,
        answer=result.answer,
        citations=[CitationResponse(**citation.__dict__) for citation in result.citations],
        usage=result.usage,
        timings_ms=result.timings_ms,
        finish_reason=result.finish_reason,
        invalid_citation_ids=result.invalid_citation_ids,
    )
