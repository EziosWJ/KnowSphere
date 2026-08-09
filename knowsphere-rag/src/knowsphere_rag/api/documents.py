"""文档上传与持久化索引任务内部 API。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile, status
from pydantic import BaseModel

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.errors import ApiError
from knowsphere_rag.application.documents import (
    DocumentService,
    DocumentNotFoundError,
    DocumentTooLargeError,
    KnowledgeBaseNotFoundError,
    UnsupportedDocumentError,
)
from knowsphere_rag.domain.documents import DocumentSubmission


router = APIRouter(
    prefix="/v1/knowledge-bases/{knowledge_base_id}/documents",
    tags=["documents"],
    dependencies=[Depends(require_internal_api_key)],
)


class IndexVersionResponse(BaseModel):
    version: int
    status: str
    chunk_count: int | None


class IndexJobResponse(BaseModel):
    job_id: str
    status: str


class DocumentResponse(BaseModel):
    document_id: str
    knowledge_base_id: str
    filename: str
    media_type: str
    content_hash: str
    status: str
    active_index_version: int | None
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
            status=document.status,
            active_index_version=document.active_index_version,
            metadata=document.metadata,
            created_at=document.created_at,
            updated_at=document.updated_at,
            index_version=IndexVersionResponse(
                version=submission.index_version.version,
                status=submission.index_version.status,
                chunk_count=submission.index_version.chunk_count,
            ),
            index_job=IndexJobResponse(job_id=submission.job.job_id, status=submission.job.status),
        )


async def _service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    knowledge_base_id: str,
    response: Response,
    file: Annotated[UploadFile, File(...)],
    metadata: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    service: DocumentService = Depends(_service),
) -> DocumentResponse:
    if not file.filename:
        raise ApiError(status_code=422, code="VALIDATION_ERROR", message="缺少文件名")
    try:
        parsed_metadata = _parse_metadata(metadata)
        submission = await service.submit(
            knowledge_base_id=knowledge_base_id,
            filename=file.filename,
            content=await file.read(),
            metadata=parsed_metadata,
            idempotency_key=idempotency_key,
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


@router.post("/{document_id}/reindex", response_model=DocumentResponse, status_code=status.HTTP_202_ACCEPTED)
async def reindex_document(
    knowledge_base_id: str,
    document_id: str,
    service: DocumentService = Depends(_service),
) -> DocumentResponse:
    try:
        submission = await service.reindex(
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
    return DocumentResponse.from_submission(submission)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    knowledge_base_id: str,
    document_id: str,
    service: DocumentService = Depends(_service),
) -> Response:
    try:
        await service.delete(knowledge_base_id=knowledge_base_id, document_id=document_id)
    except DocumentNotFoundError as exc:
        raise ApiError(
            status_code=404,
            code="DOCUMENT_NOT_FOUND",
            message="文档不存在",
            details={"document_id": document_id},
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
