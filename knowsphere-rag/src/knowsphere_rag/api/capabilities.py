"""供 Go 管理后台读取的 RAG 能力状态接口。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError


router = APIRouter(prefix="/v1", tags=["capabilities"])


class CapabilityStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["available", "unavailable", "degraded"]
    reason: str = Field(min_length=1, max_length=128, pattern=r"^[A-Z][A-Z0-9_]*$")
    optional: bool | None = None
    missing: list[Literal["base_url", "model", "api_key", "health_url"]] | None = None


class CapabilitySetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_management: CapabilityStatusResponse
    indexing: CapabilityStatusResponse
    question_answering: CapabilityStatusResponse
    worker: CapabilityStatusResponse
    reranker: CapabilityStatusResponse


class CapabilityReportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: CapabilitySetResponse


@router.get(
    "/capabilities",
    response_model=CapabilityReportResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(require_internal_api_key)],
    summary="读取 RAG 能力状态",
)
async def capabilities(request: Request) -> CapabilityReportResponse:
    checker = getattr(request.app.state, "capability_checker", None)
    if checker is None:
        raise ApiError(
            status_code=503,
            code="CAPABILITY_CHECKER_UNAVAILABLE",
            message="RAG 能力状态暂不可用",
            stage="dependency",
        )
    return CapabilityReportResponse.model_validate({"capabilities": await checker.check()})
