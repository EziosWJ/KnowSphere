"""知识库内部 API。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError
from knowsphere_rag.application.knowledge_bases import (
    KnowledgeBaseConflictError,
    KnowledgeBaseNotFoundError,
    KnowledgeBaseService,
    ProfileNotFoundError,
)
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)


router = APIRouter(
    prefix="/v1/knowledge-bases",
    tags=["knowledge-bases"],
    dependencies=[Depends(require_internal_api_key)],
)


class RagProfileReferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(
        default=DEFAULT_RAG_PROFILE_ID,
        min_length=1,
        max_length=64,
    )
    version: int = Field(default=DEFAULT_RAG_PROFILE_VERSION, ge=1)


class CreateKnowledgeBaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4_000)
    default_rag_profile: RagProfileReferenceRequest = Field(default_factory=RagProfileReferenceRequest)

    @field_validator("name")
    @classmethod
    def name_must_not_be_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("知识库名称不能为空")
        return value


class RagProfileReferenceResponse(BaseModel):
    profile_id: str
    version: int


class KnowledgeBaseResponse(BaseModel):
    knowledge_base_id: str
    name: str
    description: str | None
    status: str
    default_rag_profile: RagProfileReferenceResponse
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, knowledge_base: KnowledgeBase) -> KnowledgeBaseResponse:
        return cls(
            knowledge_base_id=knowledge_base.knowledge_base_id,
            name=knowledge_base.name,
            description=knowledge_base.description,
            status=knowledge_base.status,
            default_rag_profile=RagProfileReferenceResponse(
                profile_id=knowledge_base.default_rag_profile.profile_id,
                version=knowledge_base.default_rag_profile.version,
            ),
            created_at=knowledge_base.created_at,
            updated_at=knowledge_base.updated_at,
        )


class KnowledgeBaseListResponse(BaseModel):
    items: list[KnowledgeBaseResponse]
    limit: int
    offset: int


async def _service(request: Request) -> KnowledgeBaseService:
    return request.app.state.knowledge_base_service


@router.post("", response_model=KnowledgeBaseResponse, status_code=status.HTTP_201_CREATED)
async def create_knowledge_base(
    body: CreateKnowledgeBaseRequest,
    service: KnowledgeBaseService = Depends(_service),
) -> KnowledgeBaseResponse:
    try:
        knowledge_base = await service.create(
            name=body.name,
            description=body.description,
            default_rag_profile=RagProfileReference(
                profile_id=body.default_rag_profile.profile_id,
                version=body.default_rag_profile.version,
            ),
        )
    except ProfileNotFoundError as exc:
        raise ApiError(
            status_code=422,
            code="RAG_PROFILE_NOT_FOUND",
            message="指定的 RAG Profile 不存在或未启用",
            details={
                "profile_id": body.default_rag_profile.profile_id,
                "version": body.default_rag_profile.version,
            },
        ) from exc
    except KnowledgeBaseConflictError as exc:
        raise ApiError(
            status_code=409,
            code="KNOWLEDGE_BASE_CONFLICT",
            message="同名知识库已存在",
            details={"name": body.name.strip()},
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return KnowledgeBaseResponse.from_domain(knowledge_base)


@router.get("", response_model=KnowledgeBaseListResponse)
async def list_knowledge_bases(
    limit: int = 20,
    offset: int = 0,
    service: KnowledgeBaseService = Depends(_service),
) -> KnowledgeBaseListResponse:
    if not 1 <= limit <= 100:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message="limit 必须在 1 到 100 之间")
    if offset < 0:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message="offset 不能小于 0")
    items = await service.list(limit=limit, offset=offset)
    return KnowledgeBaseListResponse(
        items=[KnowledgeBaseResponse.from_domain(item) for item in items],
        limit=limit,
        offset=offset,
    )


@router.get("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
async def get_knowledge_base(
    knowledge_base_id: str,
    service: KnowledgeBaseService = Depends(_service),
) -> KnowledgeBaseResponse:
    try:
        knowledge_base = await service.get(knowledge_base_id)
    except KnowledgeBaseNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="KNOWLEDGE_BASE_NOT_FOUND",
            message="知识库不存在",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    return KnowledgeBaseResponse.from_domain(knowledge_base)
