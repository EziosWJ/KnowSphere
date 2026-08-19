from __future__ import annotations

from datetime import UTC, datetime

from haystack import Document as HaystackDocument

from knowsphere_rag.application.documents import DocumentService
from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.documents import (
    ClaimedIndexJob,
    Document,
    DocumentIndexVersion,
    IndexJob,
)
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


class _FailingPipeline:
    async def run_async(self, **kwargs):
        raise RuntimeError("embedding offline")


class _Pipelines:
    def __init__(self, store) -> None:
        self.document_store = store
        self.pipeline = _FailingPipeline()

    def indexing_pipeline(self, profile_id, profile_version, index_config):
        return self.pipeline


class _WorkerRepository:
    def __init__(self, claimed: ClaimedIndexJob) -> None:
        self.claimed = claimed
        self.error_code = None

    async def claim_next_job(self, *, worker_id: str, lease_seconds: float, max_attempts: int):
        claimed, self.claimed = self.claimed, None
        return claimed

    async def renew_lease(self, claimed, *, worker_id: str, lease_seconds: float):
        return True

    async def complete_job(self, claimed, chunk_count):
        raise AssertionError("失败任务不得完成")

    async def fail_job(self, claimed, error_code):
        self.error_code = error_code


class _DeleteRepository:
    def __init__(self, document: Document) -> None:
        self.document = document
        self.deleted: list[tuple[str, str]] = []

    async def get_document(self, knowledge_base_id: str, document_id: str):
        return self.document

    async def delete_document(self, knowledge_base_id: str, document_id: str):
        self.deleted.append((knowledge_base_id, document_id))
        document, self.document = self.document, None
        return document


async def test_failed_indexing_removes_partial_documents_from_pgvector() -> None:
    store = create_haystack_document_store(load_settings().database)
    document_id = new_prefixed_ulid("doc_")
    chunk_id = new_prefixed_ulid("chunk_")
    now = datetime.now(UTC)
    document = Document(
        document_id=document_id,
        knowledge_base_id=new_prefixed_ulid("kb_"),
        filename="failed.txt",
        media_type="text/plain",
        content_hash="f" * 64,
        storage_path="/tmp/not-used",
        rag_profile=PROFILE,
        status="indexing",
        active_index_version=None,
        metadata={},
        created_at=now,
        updated_at=now,
    )
    claimed = ClaimedIndexJob(
        job=IndexJob(new_prefixed_ulid("job_"), document_id, 2, "running"),
        document=document,
        index_version=DocumentIndexVersion(document_id, 2, PROFILE, "f" * 64, "indexing", None),
        index_config={},
    )
    repository = _WorkerRepository(claimed)
    try:
        await store.write_documents_async(
            [
                HaystackDocument(
                    id=chunk_id,
                    content="partial",
                    embedding=[1.0] + [0.0] * 1023,
                    meta={"document_id": document_id, "document_index_version": 2},
                )
            ]
        )
        await DocumentIndexWorker(repository, _Pipelines(store)).run_once()
        remaining = await store.filter_documents_async(
            filters={"field": "meta.document_id", "operator": "==", "value": document_id}
        )
        assert repository.error_code == "EMBEDDING_FAILED"
        assert remaining == []
    finally:
        await store.delete_documents_async([chunk_id])


async def test_document_delete_removes_pgvector_chunks_and_local_copy(tmp_path) -> None:
    store = create_haystack_document_store(load_settings().database)
    storage = LocalDocumentStorage(tmp_path)
    document_id = new_prefixed_ulid("doc_")
    chunk_id = new_prefixed_ulid("chunk_")
    storage_path = storage.save(document_id=document_id, filename="delete.txt", content=b"delete")
    now = datetime.now(UTC)
    document = Document(
        document_id=document_id,
        knowledge_base_id="kb_delete",
        filename="delete.txt",
        media_type="text/plain",
        content_hash="d" * 64,
        storage_path=storage_path,
        rag_profile=PROFILE,
        status="indexed",
        active_index_version=1,
        metadata={},
        created_at=now,
        updated_at=now,
    )
    try:
        await store.write_documents_async(
            [
                HaystackDocument(
                    id=chunk_id,
                    content="delete",
                    embedding=[1.0] + [0.0] * 1023,
                    meta={"document_id": document_id},
                )
            ]
        )
        repository = _DeleteRepository(document)
        service = DocumentService(repository, storage, max_upload_bytes=1024, chunk_store=store)
        await service.delete(knowledge_base_id="kb_delete", document_id=document_id)
        remaining = await store.filter_documents_async(
            filters={"field": "meta.document_id", "operator": "==", "value": document_id}
        )
        assert remaining == []
        assert not tmp_path.joinpath(document_id, "delete.txt").exists()
        assert repository.deleted == [("kb_delete", document_id)]
    finally:
        await store.delete_documents_async([chunk_id])
