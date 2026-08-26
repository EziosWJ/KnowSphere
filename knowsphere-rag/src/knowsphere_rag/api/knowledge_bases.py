"""知识库内部 API。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError, ApiErrorEnvelope
from knowsphere_rag.application.knowledge_bases import (
	KnowledgeBaseConflictError,
	KnowledgeBaseNotEmptyError,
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

_REQUEST_ID_RESPONSE_HEADER = {
    "X-Request-ID": {
        "description": "跨服务请求 ID",
        "schema": {"type": "string"},
    }
}

_ERROR_RESPONSES = {
    401: {
        "model": ApiErrorEnvelope,
        "description": "内部鉴权失败",
        "headers": _REQUEST_ID_RESPONSE_HEADER,
    },
    404: {
        "model": ApiErrorEnvelope,
        "description": "资源不存在",
        "headers": _REQUEST_ID_RESPONSE_HEADER,
    },
    409: {
        "model": ApiErrorEnvelope,
        "description": "资源冲突",
        "headers": _REQUEST_ID_RESPONSE_HEADER,
    },
    422: {
        "model": ApiErrorEnvelope,
        "description": "请求或 Profile 无效",
        "headers": _REQUEST_ID_RESPONSE_HEADER,
    },
}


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

    knowledge_base_id: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4_000)
    default_rag_profile: RagProfileReferenceRequest = Field(default_factory=RagProfileReferenceRequest)

    @field_validator("name")
    @classmethod
    def name_must_not_be_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("知识库名称不能为空")
        return value


class UpdateKnowledgeBaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4_000)

    @field_validator("name")
    @classmethod
    def name_must_not_be_whitespace(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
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
    active_index_version: int
    embedding_model_alias: str
    embedding_dimension: int | None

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
            active_index_version=knowledge_base.active_index_version,
            embedding_model_alias=knowledge_base.embedding_model_alias,
            embedding_dimension=knowledge_base.embedding_dimension,
        )


class KnowledgeBaseListResponse(BaseModel):
    items: list[KnowledgeBaseResponse]
    limit: int
    offset: int


async def _service(request: Request) -> KnowledgeBaseService:
    return request.app.state.knowledge_base_service


@router.post(
    "",
    response_model=KnowledgeBaseResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"headers": _REQUEST_ID_RESPONSE_HEADER, "description": "幂等注册已存在"},
        201: {"headers": _REQUEST_ID_RESPONSE_HEADER},
        **_ERROR_RESPONSES,
    },
)
async def create_knowledge_base(
    body: CreateKnowledgeBaseRequest,
    response: Response,
    service: KnowledgeBaseService = Depends(_service),
) -> KnowledgeBaseResponse:
    try:
        knowledge_base, created = await service.register(
            knowledge_base_id=body.knowledge_base_id,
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
            details={
                "knowledge_base_id": body.knowledge_base_id,
                "name": body.name.strip(),
            },
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return KnowledgeBaseResponse.from_domain(knowledge_base)


@router.get(
    "",
    response_model=KnowledgeBaseListResponse,
    responses={200: {"headers": _REQUEST_ID_RESPONSE_HEADER}, **_ERROR_RESPONSES},
)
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


@router.get(
    "/{knowledge_base_id}",
    response_model=KnowledgeBaseResponse,
    responses={200: {"headers": _REQUEST_ID_RESPONSE_HEADER}, **_ERROR_RESPONSES},
)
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


@router.put(
    "/{knowledge_base_id}",
    response_model=KnowledgeBaseResponse,
    responses={200: {"headers": _REQUEST_ID_RESPONSE_HEADER}, **_ERROR_RESPONSES},
)
async def update_knowledge_base(
    knowledge_base_id: str,
    body: UpdateKnowledgeBaseRequest,
    response: Response,
    service: KnowledgeBaseService = Depends(_service),
) -> KnowledgeBaseResponse:
    try:
        knowledge_base, created = await service.update(
            knowledge_base_id=knowledge_base_id,
            name=body.name,
            description=body.description,
            name_set="name" in body.model_fields_set,
            description_set="description" in body.model_fields_set,
        )
    except KnowledgeBaseNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="KNOWLEDGE_BASE_NOT_FOUND",
            message="知识库不存在",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    except KnowledgeBaseConflictError as exc:
        raise ApiError(
            status_code=409,
            code="KNOWLEDGE_BASE_CONFLICT",
            message="知识库内容冲突",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    if created:
        response.status_code = status.HTTP_201_CREATED
    return KnowledgeBaseResponse.from_domain(knowledge_base)


@router.delete(
    "/{knowledge_base_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"headers": _REQUEST_ID_RESPONSE_HEADER}, **_ERROR_RESPONSES},
)
async def delete_knowledge_base(
    knowledge_base_id: str,
    service: KnowledgeBaseService = Depends(_service),
) -> Response:
    try:
        await service.delete(knowledge_base_id=knowledge_base_id)
    except KnowledgeBaseNotEmptyError as exc:
        raise ApiError(
            status_code=409,
            code="KNOWLEDGE_BASE_NOT_EMPTY",
            message="知识库仍包含未删除文档",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    except KnowledgeBaseNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="KNOWLEDGE_BASE_NOT_FOUND",
            message="知识库不存在",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
