"""文档上传与持久化索引任务内部 API。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile, status
from pydantic import BaseModel

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError, ApiErrorEnvelope
from knowsphere_rag.application.documents import (
    DocumentService,
    DocumentNotFoundError,
    DocumentConflictError,
    DocumentCleanupError,
    DocumentTooLargeError,
    IndexJobNotFoundError,
    KnowledgeBaseNotFoundError,
    UnsupportedDocumentError,
)
from knowsphere_rag.domain.documents import DocumentStatus, DocumentSubmission, IndexJob


router = APIRouter(
    prefix="/v1/knowledge-bases/{knowledge_base_id}/documents",
    tags=["documents"],
    dependencies=[Depends(require_internal_api_key)],
)

_REQUEST_ID_RESPONSE_HEADER = {
    "X-Request-ID": {
        "description": "跨服务请求 ID",
        "schema": {"type": "string"},
    }
}

_STATUS_RESPONSES = {
    200: {"headers": _REQUEST_ID_RESPONSE_HEADER},
    401: {"model": ApiErrorEnvelope, "description": "内部鉴权失败", "headers": _REQUEST_ID_RESPONSE_HEADER},
    404: {"model": ApiErrorEnvelope, "description": "资源不存在", "headers": _REQUEST_ID_RESPONSE_HEADER},
    422: {"model": ApiErrorEnvelope, "description": "参数无效", "headers": _REQUEST_ID_RESPONSE_HEADER},
    500: {"model": ApiErrorEnvelope, "description": "状态未知或服务内部错误", "headers": _REQUEST_ID_RESPONSE_HEADER},
}

_COMMAND_RESPONSES = {
    401: {"model": ApiErrorEnvelope, "description": "内部鉴权失败", "headers": _REQUEST_ID_RESPONSE_HEADER},
    404: {"model": ApiErrorEnvelope, "description": "资源不存在", "headers": _REQUEST_ID_RESPONSE_HEADER},
    409: {"model": ApiErrorEnvelope, "description": "命令冲突", "headers": _REQUEST_ID_RESPONSE_HEADER},
    413: {"model": ApiErrorEnvelope, "description": "文档过大", "headers": _REQUEST_ID_RESPONSE_HEADER},
    422: {"model": ApiErrorEnvelope, "description": "参数或状态无效", "headers": _REQUEST_ID_RESPONSE_HEADER},
    500: {"model": ApiErrorEnvelope, "description": "服务内部错误", "headers": _REQUEST_ID_RESPONSE_HEADER},
}

ExecutionStatus = Literal["queued", "running", "succeeded", "failed"]


class IndexVersionResponse(BaseModel):
    version: int
    status: ExecutionStatus
    chunk_count: int | None
    created_at: datetime | None = None


class ExecutionErrorResponse(BaseModel):
    code: str
    stage: str
    message: str


class IndexJobResponse(BaseModel):
    job_id: str
    document_id: str
    knowledge_base_id: str
    status: ExecutionStatus
    attempts: int
    queued_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None = None
    error_stage: str | None = None
    error_message: str | None = None
    error: ExecutionErrorResponse | None = None
    lease_expires_at: datetime | None = None
    last_claimed_by: str | None = None


class DocumentResponse(BaseModel):
    document_id: str
    knowledge_base_id: str
    filename: str
    media_type: str
    content_hash: str
    status: ExecutionStatus
    active_index_version: int | None
    active_chunk_count: int | None
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    index_version: IndexVersionResponse
    index_job: IndexJobResponse

    @classmethod
    def from_submission(cls, submission: DocumentSubmission) -> DocumentResponse:
        document = submission.document
        return cls(
            document_id=document.document_id,
            knowledge_base_id=document.knowledge_base_id,
            filename=document.filename,
            media_type=document.media_type,
            content_hash=document.content_hash,
            status=_public_status(document.status),
            active_index_version=document.active_index_version,
            active_chunk_count=(
                submission.index_version.chunk_count
                if document.active_index_version == submission.index_version.version
                else None
            ),
            metadata=document.metadata,
            created_at=document.created_at,
            updated_at=document.updated_at,
            index_version=IndexVersionResponse(
                version=submission.index_version.version,
                status=_public_status(submission.index_version.status),
                chunk_count=submission.index_version.chunk_count,
                created_at=submission.index_version.created_at,
            ),
            index_job=_job_response(submission.job, submission.document.knowledge_base_id),
        )

    @classmethod
    def from_status(cls, status: DocumentStatus) -> DocumentResponse:
        return cls(
            document_id=status.document_id,
            knowledge_base_id=status.knowledge_base_id,
            filename=status.filename,
            media_type=status.media_type,
            content_hash=status.content_hash,
            status=_public_status(status.index_job.status),
            active_index_version=status.active_index_version,
            active_chunk_count=status.active_chunk_count,
            metadata=status.metadata,
            created_at=status.created_at,
            updated_at=status.updated_at,
            index_version=IndexVersionResponse(
                version=status.index_version.version,
                status=_public_status(status.index_version.status),
                chunk_count=status.index_version.chunk_count,
                created_at=status.index_version.created_at,
            ),
            index_job=_job_response(status.index_job, status.knowledge_base_id),
        )


def _public_status(value: str) -> str:
    normalized = {
        "queued": "queued",
        "indexing": "running",
        "running": "running",
        "indexed": "succeeded",
        "succeeded": "succeeded",
        "failed": "failed",
    }.get(value)
    if normalized is None:
        raise ApiError(
            status_code=500,
            code="DOCUMENT_EXECUTION_STATE_UNKNOWN",
            message="文档执行状态未知",
            stage="execution_state",
        )
    return normalized


def _job_response(job: IndexJob, knowledge_base_id: str) -> IndexJobResponse:
    error = None
    if job.error_code:
        error = ExecutionErrorResponse(
            code=job.error_code,
            stage=job.error_stage or "worker",
            message=job.error_message or _safe_error_message(job.error_code),
        )
    return IndexJobResponse(
        job_id=job.job_id,
        document_id=job.document_id,
        knowledge_base_id=knowledge_base_id,
        status=_public_status(job.status),
        attempts=job.attempts,
        queued_at=job.queued_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        error_code=job.error_code,
        error_stage=job.error_stage,
        error_message=job.error_message,
        error=error,
        lease_expires_at=getattr(job, "lease_expires_at", None),
        last_claimed_by=getattr(job, "last_claimed_by", None),
    )


def _safe_error_message(code: str) -> str:
    return {
        "EMBEDDING_FAILED": "Embedding 模型执行失败",
        "DOCUMENT_PARSE_FAILED": "文档解析失败",
        "INDEXING_FAILED": "索引 Worker 执行失败",
        "WORKER_LEASE_EXHAUSTED": "索引 Worker 尝试次数已耗尽",
    }.get(code, "索引 Worker 执行失败")


async def _service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.get("/{document_id}", response_model=DocumentResponse, responses=_STATUS_RESPONSES)
async def get_document_status(
    knowledge_base_id: str,
    document_id: str,
    request_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
    service: DocumentService = Depends(_service),
) -> DocumentResponse:
    _ = request_id
    try:
        status_projection = await service.get_status(
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
        )
    except DocumentNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="DOCUMENT_NOT_FOUND",
            message="文档不存在",
            details={"document_id": document_id},
        ) from exc
    return DocumentResponse.from_status(status_projection)


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        **_COMMAND_RESPONSES,
        200: {"model": DocumentResponse, "description": "幂等复用", "headers": _REQUEST_ID_RESPONSE_HEADER},
        201: {"headers": _REQUEST_ID_RESPONSE_HEADER},
    },
)
async def upload_document(
    knowledge_base_id: str,
    response: Response,
    file: Annotated[UploadFile, File(...)],
    document_id: Annotated[str | None, Form()] = None,
    metadata: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    request_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
    service: DocumentService = Depends(_service),
) -> DocumentResponse:
    _ = request_id
    if not file.filename:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message="缺少文件名")
    try:
        parsed_metadata = _parse_metadata(metadata)
        submission = await service.submit_stream(
            knowledge_base_id=knowledge_base_id,
            filename=file.filename,
            stream=file.file,
            metadata=parsed_metadata,
            idempotency_key=idempotency_key,
            document_id=document_id,
        )
    except KnowledgeBaseNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="KNOWLEDGE_BASE_NOT_FOUND",
            message="知识库不存在或不可用",
            details={"knowledge_base_id": knowledge_base_id},
        ) from exc
    except UnsupportedDocumentError as exc:
        raise ApiError(status_code=422, code="UNSUPPORTED_DOCUMENT", message=str(exc)) from exc
    except DocumentTooLargeError as exc:
        raise ApiError(status_code=413, code="DOCUMENT_TOO_LARGE", message=str(exc)) from exc
    except DocumentConflictError as exc:
        raise ApiError(status_code=409, code="DOCUMENT_CONFLICT", message=str(exc)) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    if not submission.created:
        response.status_code = status.HTTP_200_OK
    return DocumentResponse.from_submission(submission)


def _parse_metadata(value: str | None) -> dict[str, Any]:
    if value is None or not value.strip():
        return {}
    try:
        metadata = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("metadata 必须是 JSON 对象") from exc
    if not isinstance(metadata, dict):
        raise ValueError("metadata 必须是 JSON 对象")
    return metadata


def _normalize_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 128:
        raise ValueError("Idempotency-Key 必须为 1 到 128 个字符")
    return normalized


@router.post(
    "/{document_id}/reindex",
    response_model=DocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        **_COMMAND_RESPONSES,
        200: {"model": DocumentResponse, "description": "幂等复用", "headers": _REQUEST_ID_RESPONSE_HEADER},
        202: {"headers": _REQUEST_ID_RESPONSE_HEADER},
    },
)
async def reindex_document(
    knowledge_base_id: str,
    document_id: str,
    response: Response,
    request_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    service: DocumentService = Depends(_service),
) -> DocumentResponse:
    _ = request_id
    try:
        submission = await service.reindex(
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            idempotency_key=idempotency_key,
        )
    except DocumentNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="DOCUMENT_NOT_FOUND",
            message="文档不存在",
            details={"document_id": document_id},
        ) from exc
    except DocumentConflictError as exc:
        raise ApiError(status_code=409, code="DOCUMENT_COMMAND_NOT_ALLOWED", message=str(exc)) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    if not submission.created:
        response.status_code = status.HTTP_200_OK
    return DocumentResponse.from_submission(submission)


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_COMMAND_RESPONSES, 204: {"headers": _REQUEST_ID_RESPONSE_HEADER}},
)
async def delete_document(
    knowledge_base_id: str,
    document_id: str,
    request_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    service: DocumentService = Depends(_service),
) -> Response:
    _ = request_id
    try:
        _normalize_idempotency_key(idempotency_key)
        await service.delete(knowledge_base_id=knowledge_base_id, document_id=document_id)
    except DocumentNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="DOCUMENT_NOT_FOUND",
            message="文档不存在",
            details={"document_id": document_id},
        ) from exc
    except DocumentCleanupError as exc:
        raise ApiError(
            status_code=502,
            code="DOCUMENT_CLEANUP_PENDING",
            message=str(exc),
            stage="delete",
            retryable=True,
        ) from exc
    except ValueError as exc:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


job_router = APIRouter(
    prefix="/v1/index-jobs",
    tags=["index-jobs"],
    dependencies=[Depends(require_internal_api_key)],
)


@job_router.get("/{job_id}", response_model=IndexJobResponse, responses=_STATUS_RESPONSES)
async def get_index_job_status(
    job_id: str,
    request_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
    service: DocumentService = Depends(_service),
) -> IndexJobResponse:
    _ = request_id
    try:
        status_projection = await service.get_job_status(job_id=job_id)
    except IndexJobNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="INDEX_JOB_NOT_FOUND",
            message="索引任务不存在",
            details={"job_id": job_id},
        ) from exc
    return _job_response(status_projection.index_job, status_projection.knowledge_base_id)
