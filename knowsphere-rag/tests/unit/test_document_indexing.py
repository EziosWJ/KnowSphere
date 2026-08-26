from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from haystack import Document as HaystackDocument
from haystack.components.converters import (
    DOCXToDocument,
    MarkdownToDocument,
    PyPDFToDocument,
    TextFileToDocument,
)
from haystack.components.routers import FileTypeRouter

from knowsphere_rag.application.documents import DocumentService, UnsupportedDocumentError
from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.domain.documents import (
    ClaimedIndexJob,
    Document,
    DocumentIndexVersion,
    DocumentSubmission,
    IndexJob,
)
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.infrastructure.document_repository import _reindex_job_id
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app
from knowsphere_rag.pipelines.components import IndexMetadataComponent, TokenWindowSplitter
from knowsphere_rag.pipelines.factory import SUPPORTED_MIME_TYPES


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


def test_reindex_idempotency_key_reuses_existing_job_identity_without_new_schema() -> None:
    first = _reindex_job_id("doc_reindex", "retry-1")
    assert first == _reindex_job_id("doc_reindex", "retry-1")
    assert first.startswith("job_")
    assert len(first) <= 64
    assert first != _reindex_job_id("doc_reindex", "retry-2")
    assert first != _reindex_job_id("doc_other", "retry-1")


class _Repository:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.knowledge_base = KnowledgeBase(
            knowledge_base_id="kb_test",
            name="测试知识库",
            description=None,
            status="enabled",
            default_rag_profile=PROFILE,
            created_at=now,
            updated_at=now,
        )
        self.submission: DocumentSubmission | None = None
        self.reindex_submissions: dict[str, DocumentSubmission] = {}

    async def get_knowledge_base(self, knowledge_base_id: str) -> KnowledgeBase | None:
        return self.knowledge_base if knowledge_base_id == self.knowledge_base.knowledge_base_id else None

    async def create_or_reuse(
        self, submission: DocumentSubmission, *, idempotency_key: str | None
    ) -> DocumentSubmission:
        if self.submission:
            return DocumentSubmission(
                document=self.submission.document,
                index_version=self.submission.index_version,
                job=self.submission.job,
                created=False,
            )
        self.submission = submission
        return submission

    async def get_document(self, knowledge_base_id: str, document_id: str) -> Document | None:
        if self.submission and knowledge_base_id == "kb_test" and document_id == self.submission.document.document_id:
            return self.submission.document
        return None

    async def create_reindex(
        self, document: Document, *, idempotency_key: str | None = None
    ) -> DocumentSubmission:
        assert self.submission is not None
        if idempotency_key is not None and idempotency_key in self.reindex_submissions:
            previous = self.reindex_submissions[idempotency_key]
            return DocumentSubmission(
                document=previous.document,
                index_version=previous.index_version,
                job=previous.job,
                created=False,
            )
        result = DocumentSubmission(
            document=document,
            index_version=DocumentIndexVersion(
                document.document_id, 2, document.rag_profile, document.content_hash, "queued", None
            ),
            job=IndexJob("job_reindex", document.document_id, 2, "queued"),
            created=True,
        )
        if idempotency_key is not None:
            self.reindex_submissions[idempotency_key] = result
        return result

    async def delete_document(self, knowledge_base_id: str, document_id: str) -> Document | None:
        document = await self.get_document(knowledge_base_id, document_id)
        self.submission = None
        return document


def test_index_metadata_component_accepts_and_fences_claim_token() -> None:
    result = IndexMetadataComponent().run(
        documents=[HaystackDocument(content="chunk")],
        knowledge_base_id="kb_test",
        knowledge_base_index_version=1,
        document_id="doc_test",
        document_index_version=2,
        source_filename="guide.md",
        metadata={"source": "fixture"},
        index_claim_token="claim_test",
    )

    metadata = result["documents"][0].meta
    assert metadata["index_claim_token"] == "claim_test"
    assert metadata["document_claim_key"] == "doc_test:2:claim_test"


async def test_document_service_creates_prefixed_resources_and_reuses_identical_content(
    tmp_path: Path,
) -> None:
    repository = _Repository()
    service = DocumentService(repository, LocalDocumentStorage(tmp_path), max_upload_bytes=1024)

    first = await service.submit(
        knowledge_base_id="kb_test",
        filename="guide.md",
        content=b"# Guide\n\nUse the service.",
        metadata={"source": "fixture", "priority": 1},
        idempotency_key="retry-1",
    )
    duplicate = await service.submit(
        knowledge_base_id="kb_test",
        filename="guide.md",
        content=b"# Guide\n\nUse the service.",
        metadata={},
        idempotency_key="retry-1",
    )

    assert first.created
    assert first.document.document_id.startswith("doc_")
    assert first.job.job_id.startswith("job_")
    assert Path(first.document.storage_path).exists()
    assert not duplicate.created
    assert duplicate.document.document_id == first.document.document_id
    assert len(list(tmp_path.glob("*/*"))) == 1


async def test_document_service_rejects_unsupported_file(tmp_path: Path) -> None:
    service = DocumentService(_Repository(), LocalDocumentStorage(tmp_path), max_upload_bytes=1024)

    with pytest.raises(UnsupportedDocumentError):
        await service.submit(
            knowledge_base_id="kb_test",
            filename="guide.xlsx",
            content=b"not supported",
            metadata={},
            idempotency_key=None,
        )


async def test_upload_api_returns_created_then_reused_document(tmp_path: Path) -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = DocumentService(
        _Repository(), LocalDocumentStorage(tmp_path), max_upload_bytes=1024
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        request = {
            "headers": {"X-API-Key": "test-key", "Idempotency-Key": "retry-1"},
            "files": {"file": ("guide.md", b"# Guide\n\nUse the service.", "text/markdown")},
            "data": {"metadata": '{"source":"fixture"}'},
        }
        created = await client.post("/v1/knowledge-bases/kb_test/documents", **request)
        reused = await client.post("/v1/knowledge-bases/kb_test/documents", **request)
        document_id = created.json()["document_id"]
        reindexed = await client.post(
            f"/v1/knowledge-bases/kb_test/documents/{document_id}/reindex",
            headers={"X-API-Key": "test-key", "Idempotency-Key": "reindex-1"},
        )
        reindexed_again = await client.post(
            f"/v1/knowledge-bases/kb_test/documents/{document_id}/reindex",
            headers={"X-API-Key": "test-key", "Idempotency-Key": "reindex-1"},
        )
        deleted = await client.delete(
            f"/v1/knowledge-bases/kb_test/documents/{document_id}",
            headers={"X-API-Key": "test-key"},
        )

    assert created.status_code == 201
    assert created.json()["document_id"].startswith("doc_")
    assert created.json()["index_job"]["job_id"].startswith("job_")
    assert reused.status_code == 200
    assert reused.json()["document_id"] == created.json()["document_id"]
    assert reindexed.status_code == 202
    assert reindexed.json()["index_version"]["version"] == 2
    assert reindexed_again.status_code == 200
    assert reindexed_again.json()["index_job"]["job_id"] == reindexed.json()["index_job"]["job_id"]
    assert deleted.status_code == 204


@pytest.mark.parametrize("filename", ["sample.txt", "sample.md", "sample.docx", "sample.pdf"])
def test_haystack_parser_reads_all_supported_fixture_types(filename: str) -> None:
    path = Path(__file__).parents[1] / "fixtures" / "documents" / filename
    media_type = {
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pdf": "application/pdf",
    }[path.suffix]

    routed = FileTypeRouter(SUPPORTED_MIME_TYPES, raise_on_failure=True).run(sources=[path])
    converter = {
        ".txt": TextFileToDocument(),
        ".md": MarkdownToDocument(),
        ".docx": DOCXToDocument(),
        ".pdf": PyPDFToDocument(),
    }[path.suffix]
    documents = converter.run(sources=routed[media_type])["documents"]
    content = "\n\n".join(document.content or "" for document in documents)
    chunks = TokenWindowSplitter(8, 2)(content)

    assert "Knowledge test document" in content
    assert len(chunks) >= 2


class _WorkerRepository:
    def __init__(self, claimed: ClaimedIndexJob) -> None:
        self.claimed = claimed
        self.completed = []
        self.failed = []

    async def claim_next_job(
        self, *, worker_id: str, lease_seconds: float, max_attempts: int
    ) -> ClaimedIndexJob | None:
        result, self.claimed = self.claimed, None  # type: ignore[assignment]
        return result

    async def renew_lease(
        self, claimed: ClaimedIndexJob, *, worker_id: str, lease_seconds: float
    ) -> bool:
        return True

    async def complete_job(self, claimed: ClaimedIndexJob, chunk_count: int) -> bool:
        self.completed = chunk_count
        return True

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> bool:
        self.failed.append(error_code)
        return True


class _IndexPipeline:
    def __init__(self) -> None:
        self.data = None

    async def run_async(self, *, data, include_outputs_from):
        self.data = data
        return {"writer": {"documents_written": 2}}


class _Store:
    def __init__(self, documents=None) -> None:
        self.documents = documents or []
        self.filters = []
        self.deleted = []

    async def filter_documents_async(self, *, filters):
        self.filters.append(filters)
        return self.documents

    async def delete_documents_async(self, document_ids):
        self.deleted.extend(document_ids)


class _IndexPipelines:
    def __init__(self) -> None:
        self.pipeline = _IndexPipeline()
        self.document_store = _Store()

    def indexing_pipeline(self, profile_id, profile_version, index_config):
        return self.pipeline


async def test_worker_claims_and_completes_durable_job() -> None:
    now = datetime.now(UTC)
    document = Document(
        document_id="doc_test", knowledge_base_id="kb_test", filename="guide.txt", media_type="text/plain",
        content_hash="a" * 64, storage_path="unused", rag_profile=PROFILE, status="queued",
        active_index_version=None, metadata={"source": "fixture"}, created_at=now, updated_at=now,
    )
    version = DocumentIndexVersion("doc_test", 1, PROFILE, "a" * 64, "queued", None)
    claimed = ClaimedIndexJob(
        job=IndexJob("job_test", "doc_test", 1, "running"), document=document,
        index_version=version, index_config={"chunk_size": 3, "chunk_overlap": 1},
    )
    repository = _WorkerRepository(claimed)
    pipelines = _IndexPipelines()
    worker = DocumentIndexWorker(repository, pipelines)  # type: ignore[arg-type]

    assert await worker.run_once()
    assert repository.completed == 2
    assert pipelines.pipeline.data["metadata"]["document_id"] == "doc_test"
    assert not await worker.run_once()


async def test_worker_cleans_partial_haystack_documents_after_failure() -> None:
    now = datetime.now(UTC)
    document = Document(
        document_id="doc_failed", knowledge_base_id="kb_test", filename="guide.txt", media_type="text/plain",
        content_hash="b" * 64, storage_path="missing", rag_profile=PROFILE, status="queued",
        active_index_version=None, metadata={}, created_at=now, updated_at=now,
    )
    claimed = ClaimedIndexJob(
        job=IndexJob("job_failed", "doc_failed", 2, "running"), document=document,
        index_version=DocumentIndexVersion("doc_failed", 2, PROFILE, "b" * 64, "queued", None),
        index_config={},
    )
    repository = _WorkerRepository(claimed)
    pipelines = _IndexPipelines()
    pipelines.document_store = _Store([HaystackDocument(id="chunk_partial", content="partial")])

    async def fail(**kwargs):
        raise RuntimeError("embedding offline")

    pipelines.pipeline.run_async = fail
    worker = DocumentIndexWorker(repository, pipelines)  # type: ignore[arg-type]

    assert await worker.run_once()
    assert repository.failed == ["EMBEDDING_FAILED"]
    assert pipelines.document_store.deleted == ["chunk_partial"]
