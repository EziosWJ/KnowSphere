"""仅检索、不调用最终 Chat 模型的内部 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError
from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    KnowledgeBaseIndexesUnavailableError,
    RetrievalService,
)
from knowsphere_rag.infrastructure.model_clients import ModelClientError


router = APIRouter(prefix="/v1/retrieval", tags=["retrieval"], dependencies=[Depends(require_internal_api_key)])


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4_000)
    knowledge_base_ids: list[str] = Field(min_length=1, max_length=10)
    metadata_filter: dict[str, Any] = Field(default_factory=dict)
    debug: bool = False


class CandidateResponse(BaseModel):
    chunk_id: str
    document_id: str
    content: str
    metadata: dict[str, Any]
    vector_score: float
    rerank_score: float | None


class RetrievalResponse(BaseModel):
    status: str
    candidates: list[CandidateResponse]
    reranker_degraded: bool
    debug: dict[str, Any] | None


async def _service(request: Request) -> RetrievalService:
    return request.app.state.retrieval_service


@router.post("", response_model=RetrievalResponse)
async def retrieve(
    body: RetrievalRequest,
    request: Request,
    service: RetrievalService = Depends(_service),
) -> RetrievalResponse:
    try:
        result = await service.retrieve(
            query=body.query,
            knowledge_base_ids=body.knowledge_base_ids,
            metadata_filter=body.metadata_filter,
            debug=body.debug,
            request_id=request.state.request_id,
        )
    except IncompatibleKnowledgeBaseIndexesError as exc:
        raise ApiError(
            status_code=422,
            code="INCOMPATIBLE_KNOWLEDGE_BASE_INDEXES",
            message=str(exc),
            stage="retrieval",
        ) from exc
    except KnowledgeBaseIndexesUnavailableError as exc:
        raise ApiError(
            status_code=422,
            code="KNOWLEDGE_BASE_INDEXES_UNAVAILABLE",
            message=str(exc),
            stage="retrieval",
            details={"knowledge_base_ids": exc.knowledge_base_ids},
        ) from exc
    except ModelClientError as exc:
        raise ApiError(status_code=503, code="MODEL_UNAVAILABLE", message=str(exc), stage=exc.stage) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return RetrievalResponse(
        status=result.status,
        candidates=[CandidateResponse(**candidate.__dict__) for candidate in result.candidates],
        reranker_degraded=result.reranker_degraded,
        debug=result.debug,
    )
