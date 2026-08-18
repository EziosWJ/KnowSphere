"""文档提交用例：校验、去重、保存副本并创建持久化索引任务。"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from knowsphere_rag.domain.documents import Document, DocumentIndexVersion, DocumentSubmission, IndexJob
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage


SUPPORTED_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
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

    async def create_reindex(self, document: Document) -> DocumentSubmission: ...

    async def delete_document(self, knowledge_base_id: str, document_id: str) -> Document | None: ...


class KnowledgeBaseNotFoundError(Exception):
    pass


class UnsupportedDocumentError(ValueError):
    pass


class DocumentTooLargeError(ValueError):
    pass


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
        knowledge_base = await self._repository.get_knowledge_base(knowledge_base_id)
        if knowledge_base is None:
            raise KnowledgeBaseNotFoundError
        if len(content) > self._max_upload_bytes:
            raise DocumentTooLargeError("上传文件超过大小限制")

        media_type = _media_type_for(filename)
        normalized_metadata = _validate_metadata(metadata)
        document_id = new_prefixed_ulid("doc_")
        content_hash = hashlib.sha256(content).hexdigest()
        storage_path = self._storage.save(
            document_id=document_id,
            filename=filename,
            content=content,
        )
        now = datetime.now(UTC)
        document = Document(
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            filename=Path(filename).name,
            media_type=media_type,
            content_hash=content_hash,
            storage_path=storage_path,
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
            content_hash=content_hash,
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
        stored = await self._repository.create_or_reuse(
            requested,
            idempotency_key=_normalize_idempotency_key(idempotency_key),
        )
        if not stored.created:
            self._storage.delete(storage_path)
        return stored

    async def reindex(
        self, *, knowledge_base_id: str, document_id: str
    ) -> DocumentSubmission:
        document = await self._repository.get_document(knowledge_base_id, document_id)
        if document is None:
            raise DocumentNotFoundError
        return await self._repository.create_reindex(document)

    async def delete(self, *, knowledge_base_id: str, document_id: str) -> None:
        document = await self._repository.delete_document(knowledge_base_id, document_id)
        if document is None:
            raise DocumentNotFoundError
        if self._chunk_store is not None:
            chunks = await self._chunk_store.filter_documents_async(
                filters={
                    "field": "meta.document_id",
                    "operator": "==",
                    "value": document_id,
                }
            )
            if chunks:
                await self._chunk_store.delete_documents_async([chunk.id for chunk in chunks])
        self._storage.delete(document.storage_path)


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
