from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from knowsphere_rag.application.documents import DocumentCleanupError, DocumentService
from knowsphere_rag.application.knowledge_bases import KnowledgeBaseService
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.domain.documents import Document
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.main import create_app


PROFILE = RagProfileReference("profile_test", 1)


def _document(path: str = "/tmp/document.txt") -> Document:
    now = datetime.now(UTC)
    return Document(
        document_id="doc_delete",
        knowledge_base_id="kb_delete",
        filename="document.txt",
        media_type="text/plain",
        content_hash="a" * 64,
        storage_path=path,
        rag_profile=PROFILE,
        status="indexed",
        active_index_version=1,
        metadata={},
        created_at=now,
        updated_at=now,
    )


class _DeleteRepository:
    def __init__(self, document: Document | None) -> None:
        self.document = document
        self.deleted: list[Document] = []

    async def get_knowledge_base(self, knowledge_base_id: str):
        return None

    async def create_or_reuse(self, submission, *, idempotency_key):
        return submission

    async def get_document(self, knowledge_base_id: str, document_id: str):
        return self.document

    async def get_document_status(self, knowledge_base_id: str, document_id: str):
        return None

    async def get_index_job_status(self, job_id: str):
        return None

    async def create_reindex(self, document):
        raise AssertionError("not used")

    async def delete_document(self, knowledge_base_id: str, document_id: str):
        self.deleted.append(self.document)
        self.document = None
        return self.deleted[-1]


class _DeleteChunks:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.events: list[str] = []
        self.documents = [SimpleNamespace(id="chunk_1"), SimpleNamespace(id="chunk_2")]

    async def filter_documents_async(self, *, filters):
        self.events.append("filter")
        return self.documents

    async def delete_documents_async(self, document_ids: list[str]) -> None:
        self.events.append("delete_chunks")
        self.documents = self.documents[1:]
        if self.fail:
            raise RuntimeError("partial vector cleanup")


class _Storage(LocalDocumentStorage):
    def __init__(self, root: Path, events: list[str]) -> None:
        super().__init__(root)
        self.events = events

    def delete(self, storage_path: str) -> None:
        self.events.append("storage")
        super().delete(storage_path)


@pytest.mark.asyncio
async def test_document_delete_cleans_vectors_and_storage_before_authoritative_record(tmp_path: Path) -> None:
    storage_path = tmp_path / "doc_delete" / "document.txt"
    storage_path.parent.mkdir()
    storage_path.write_text("content")
    repository = _DeleteRepository(_document(str(storage_path)))
    events: list[str] = []
    chunks = _DeleteChunks()
    storage = _Storage(tmp_path, events)
    service = DocumentService(repository, storage, max_upload_bytes=1024, chunk_store=chunks)

    await service.delete(knowledge_base_id="kb_delete", document_id="doc_delete")

    assert chunks.events == ["filter", "delete_chunks"]
    assert events == ["storage"]
    assert repository.deleted[0].document_id == "doc_delete"
    assert repository.document is None


@pytest.mark.asyncio
async def test_document_delete_retains_locator_when_vector_cleanup_is_partial(tmp_path: Path) -> None:
    repository = _DeleteRepository(_document(str(tmp_path / "missing.txt")))
    chunks = _DeleteChunks(fail=True)
    service = DocumentService(
        repository,
        LocalDocumentStorage(tmp_path),
        max_upload_bytes=1024,
        chunk_store=chunks,
    )

    with pytest.raises(RuntimeError, match="partial vector cleanup"):
        await service.delete(knowledge_base_id="kb_delete", document_id="doc_delete")

    assert repository.deleted == []
    assert repository.document is not None


@pytest.mark.asyncio
async def test_document_delete_missing_projection_is_idempotent(tmp_path: Path) -> None:
    repository = _DeleteRepository(None)
    service = DocumentService(repository, LocalDocumentStorage(tmp_path), max_upload_bytes=1024)

    await service.delete(knowledge_base_id="kb_delete", document_id="doc_delete")
    assert repository.deleted == []


class _KnowledgeBaseDeleteRepository:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.item = KnowledgeBase(
            knowledge_base_id="kb_delete",
            name="删除库",
            description=None,
            status="enabled",
            default_rag_profile=PROFILE,
            created_at=now,
            updated_at=now,
        )
        self.documents = False
        self.deleted = 0

    async def profile_is_enabled(self, profile):
        return True

    async def create(self, knowledge_base):
        return knowledge_base

    async def register(self, knowledge_base):
        return knowledge_base, True

    async def update(self, knowledge_base):
        return knowledge_base

    async def get(self, knowledge_base_id):
        return self.item

    async def list(self, *, limit, offset):
        return [self.item]

    async def has_documents(self, knowledge_base_id: str) -> bool:
        return self.documents

    async def delete(self, knowledge_base_id: str) -> None:
        self.deleted += 1
        self.item = KnowledgeBase(
            knowledge_base_id=self.item.knowledge_base_id,
            name=self.item.name,
            description=self.item.description,
            status="deleted",
            default_rag_profile=self.item.default_rag_profile,
            created_at=self.item.created_at,
            updated_at=datetime.now(UTC),
        )


@pytest.mark.asyncio
async def test_knowledge_base_delete_is_empty_and_idempotent() -> None:
    repository = _KnowledgeBaseDeleteRepository()
    service = KnowledgeBaseService(repository)

    await service.delete(knowledge_base_id="kb_delete")
    await service.delete(knowledge_base_id="kb_delete")

    assert repository.deleted == 1


class _DeleteDocumentApiService:
    async def delete(self, *, knowledge_base_id: str, document_id: str) -> None:
        return None


class _CleanupPendingDocumentApiService:
    async def delete(self, *, knowledge_base_id: str, document_id: str) -> None:
        raise DocumentCleanupError("执行副本清理失败")


class _DeleteKnowledgeBaseApiService:
    async def delete(self, *, knowledge_base_id: str) -> None:
        return None


@pytest.mark.asyncio
async def test_delete_routes_are_internal_and_return_no_content() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _DeleteDocumentApiService()
    app.state.knowledge_base_service = _DeleteKnowledgeBaseApiService()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        document = await client.delete(
            "/v1/knowledge-bases/kb_delete/documents/doc_delete",
            headers={"X-API-Key": "test-key"},
        )
        knowledge_base = await client.delete(
            "/v1/knowledge-bases/kb_delete",
            headers={"X-API-Key": "test-key"},
        )

    assert document.status_code == 204
    assert knowledge_base.status_code == 204


@pytest.mark.asyncio
async def test_delete_cleanup_failure_is_stable_and_retryable() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _CleanupPendingDocumentApiService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.delete(
            "/v1/knowledge-bases/kb_delete/documents/doc_delete",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_delete_retry"},
        )

    assert response.status_code == 502
    assert response.headers["X-Request-ID"] == "req_delete_retry"
    assert response.json()["request_id"] == "req_delete_retry"
    assert response.json()["error"] == {
        "code": "DOCUMENT_CLEANUP_PENDING",
        "message": "执行副本清理失败",
        "stage": "delete",
        "retryable": True,
        "details": {},
    }
