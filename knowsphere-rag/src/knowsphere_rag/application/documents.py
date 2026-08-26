"""文档提交用例：校验、去重、保存副本并创建持久化索引任务。"""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from knowsphere_rag.domain.documents import (
    Document,
    DocumentIndexVersion,
    DocumentStatus,
    DocumentSubmission,
    IndexJob,
)
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase
from knowsphere_rag.infrastructure.document_storage import (
    DocumentStorageTooLargeError,
    LocalDocumentStorage,
)


SUPPORTED_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
}


class DocumentRepository(Protocol):
    async def get_knowledge_base(self, knowledge_base_id: str) -> KnowledgeBase | None: ...

    async def create_or_reuse(
        self,
        submission: DocumentSubmission,
        *,
        idempotency_key: str | None,
    ) -> DocumentSubmission: ...

    async def get_document(
        self, knowledge_base_id: str, document_id: str
    ) -> Document | None: ...

    async def get_document_status(
        self, knowledge_base_id: str, document_id: str
    ) -> DocumentStatus | None: ...

    async def get_index_job_status(self, job_id: str) -> DocumentStatus | None: ...

    async def create_reindex(
        self, document: Document, *, idempotency_key: str | None = None
    ) -> DocumentSubmission: ...

    async def delete_document(self, knowledge_base_id: str, document_id: str) -> Document | None: ...


class KnowledgeBaseNotFoundError(Exception):
    pass


class UnsupportedDocumentError(ValueError):
    pass


class DocumentTooLargeError(ValueError):
    pass


class DocumentConflictError(ValueError):
    pass


class IndexJobNotFoundError(Exception):
    pass


class DocumentCleanupError(RuntimeError):
    """执行侧副本尚未确认清理，权威文档必须保留以便重试。"""


class DocumentService:
    def __init__(
        self,
        repository: DocumentRepository,
        storage: LocalDocumentStorage,
        *,
        max_upload_bytes: int,
        chunk_store: ChunkStore | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._max_upload_bytes = max_upload_bytes
        self._chunk_store = chunk_store

    async def submit(
        self,
        *,
        knowledge_base_id: str,
        filename: str,
        content: bytes,
        metadata: dict[str, Any],
        idempotency_key: str | None,
    ) -> DocumentSubmission:
        return await self.submit_stream(
            knowledge_base_id=knowledge_base_id,
            filename=filename,
            stream=io.BytesIO(content),
            metadata=metadata,
            idempotency_key=idempotency_key,
        )

    async def submit_stream(
        self,
        *,
        knowledge_base_id: str,
        filename: str,
        stream: Any,
        metadata: dict[str, Any],
        idempotency_key: str | None,
        document_id: str | None = None,
    ) -> DocumentSubmission:
        _validate_knowledge_base_id(knowledge_base_id)
        knowledge_base = await self._repository.get_knowledge_base(knowledge_base_id)
        if knowledge_base is None:
            raise KnowledgeBaseNotFoundError

        media_type = _media_type_for(filename)
        normalized_metadata = _validate_metadata(metadata)
        upstream_document_id = _normalize_document_id(document_id)
        normalized_idempotency_key = _normalize_idempotency_key(idempotency_key)
        if upstream_document_id is not None and normalized_idempotency_key is None:
            normalized_idempotency_key = upstream_document_id
        document_id = upstream_document_id or new_prefixed_ulid("doc_")
        try:
            stored = self._storage.save_stream(
                document_id=document_id,
                filename=filename,
                stream=stream,
                max_upload_bytes=self._max_upload_bytes,
            )
        except DocumentStorageTooLargeError as exc:
            raise DocumentTooLargeError("上传文件超过大小限制") from exc
        if stored.size < 1:
            self._storage.delete(stored.path)
            raise ValueError("上传文件不能为空")
        now = datetime.now(UTC)
        document = Document(
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            filename=Path(filename).name,
            media_type=media_type,
            content_hash=stored.content_hash,
            storage_path=stored.path,
            rag_profile=knowledge_base.default_rag_profile,
            status="queued",
            active_index_version=None,
            metadata=normalized_metadata,
            created_at=now,
            updated_at=now,
        )
        version = DocumentIndexVersion(
            document_id=document_id,
            version=1,
            rag_profile=knowledge_base.default_rag_profile,
            content_hash=stored.content_hash,
            status="queued",
            chunk_count=None,
            knowledge_base_index_version=knowledge_base.active_index_version,
        )
        job = IndexJob(
            job_id=new_prefixed_ulid("job_"),
            document_id=document_id,
            document_index_version=1,
            status="queued",
        )
        requested = DocumentSubmission(document=document, index_version=version, job=job, created=True)
        try:
            stored = await self._repository.create_or_reuse(
                requested,
                idempotency_key=normalized_idempotency_key,
            )
        except Exception:
            self._storage.delete(document.storage_path)
            raise
        if not stored.created:
            self._storage.delete(document.storage_path)
        return stored

    async def reindex(
        self, *, knowledge_base_id: str, document_id: str, idempotency_key: str | None = None
    ) -> DocumentSubmission:
        document = await self._repository.get_document(knowledge_base_id, document_id)
        if document is None:
            raise DocumentNotFoundError
        normalized_key = _normalize_idempotency_key(idempotency_key)
        if normalized_key is None:
            return await self._repository.create_reindex(document)
        return await self._repository.create_reindex(
            document, idempotency_key=normalized_key
        )

    async def get_status(self, *, knowledge_base_id: str, document_id: str) -> DocumentStatus:
        status = await self._repository.get_document_status(knowledge_base_id, document_id)
        if status is None:
            raise DocumentNotFoundError
        return status

    async def get_job_status(self, *, job_id: str) -> DocumentStatus:
        status = await self._repository.get_index_job_status(job_id)
        if status is None:
            raise IndexJobNotFoundError
        return status

    async def delete(self, *, knowledge_base_id: str, document_id: str) -> None:
        # Read the authoritative locator before deleting any database rows.
        # A retry after a lost response must still be able to find both the
        # storage path and the execution versions/tasks.
        document = await self._repository.get_document(knowledge_base_id, document_id)
        if document is None:
            return
        if self._chunk_store is not None:
            try:
                chunks = await self._chunk_store.filter_documents_async(
                    filters={
                        "field": "meta.document_id",
                        "operator": "==",
                        "value": document_id,
                    }
                )
                if chunks:
                    await self._chunk_store.delete_documents_async([chunk.id for chunk in chunks])
            except Exception as exc:
                raise DocumentCleanupError(str(exc) or "文档执行副本清理失败") from exc
        try:
            self._storage.delete(document.storage_path)
        except Exception as exc:
            raise DocumentCleanupError(str(exc) or "文档文件清理失败") from exc
        if Path(document.storage_path).exists():
            raise DocumentCleanupError("文档执行副本尚未清理")
        # The repository removes child jobs/versions in the same transaction
        # before the authoritative document row. If this call fails, the
        # locator remains available for another retry.
        try:
            await self._repository.delete_document(knowledge_base_id, document_id)
        except Exception as exc:
            raise DocumentCleanupError("文档权威记录清理失败") from exc


class DocumentNotFoundError(Exception):
    pass


class ChunkStore(Protocol):
    async def filter_documents_async(self, *, filters: dict[str, Any]) -> list[Any]: ...

    async def delete_documents_async(self, document_ids: list[str]) -> None: ...


def _media_type_for(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    try:
        return SUPPORTED_MEDIA_TYPES[suffix]
    except KeyError as exc:
        raise UnsupportedDocumentError("仅支持 PDF、DOCX、TXT、Markdown 文件") from exc


def _validate_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    if len(metadata) > 20:
        raise ValueError("metadata 最多包含 20 个字段")
    normalized: dict[str, Any] = {}
    for key, value in metadata.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise ValueError("metadata 字段名无效")
        if not isinstance(value, (str, int, float, bool)) and value is not None:
            raise ValueError("metadata 仅支持标量值")
        normalized[key] = value
    return normalized


def _normalize_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 128:
        raise ValueError("Idempotency-Key 必须为 1 到 128 个字符")
    return normalized


def _normalize_document_id(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if (
        not normalized.startswith("doc_")
        or len(normalized) <= len("doc_")
        or len(normalized) > 64
        or any(not (character.isalnum() or character == "_") for character in normalized)
    ):
        raise ValueError("document_id 必须是 doc_ 前缀的稳定 ID")
    return normalized


def _validate_knowledge_base_id(value: str) -> None:
    normalized = value.strip()
    if (
        not normalized.startswith("kb_")
        or len(normalized) <= len("kb_")
        or len(normalized) > 64
        or any(not (character.isalnum() or character == "_") for character in normalized)
    ):
        raise ValueError("knowledge_base_id 必须是 kb_ 前缀的稳定 ID")
