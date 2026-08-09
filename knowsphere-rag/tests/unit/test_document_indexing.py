from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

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
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app
from knowsphere_rag.pipelines.document_parser import HaystackDocumentParser, TokenChunker


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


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

    async def create_reindex(self, document: Document) -> DocumentSubmission:
        assert self.submission is not None
        return DocumentSubmission(
            document=document,
            index_version=DocumentIndexVersion(
                document.document_id, 2, document.rag_profile, document.content_hash, "queued", None
            ),
            job=IndexJob("job_reindex", document.document_id, 2, "queued"),
            created=True,
        )

    async def delete_document(self, knowledge_base_id: str, document_id: str) -> Document | None:
        document = await self.get_document(knowledge_base_id, document_id)
        self.submission = None
        return document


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
            headers={"X-API-Key": "test-key"},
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

    content = HaystackDocumentParser().extract(str(path), media_type)
    chunks = TokenChunker().split(content, chunk_size=8, chunk_overlap=2)

    assert "Knowledge test document" in content
    assert len(chunks) >= 2


class _Parser:
    def extract(self, storage_path: str, media_type: str) -> str:
        return "one two three four"


class _Embedding:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(index), 1.0] for index, _ in enumerate(texts)]


class _WorkerRepository:
    def __init__(self, claimed: ClaimedIndexJob) -> None:
        self.claimed = claimed
        self.completed = []
        self.failed = []

    async def claim_next_job(self) -> ClaimedIndexJob | None:
        result, self.claimed = self.claimed, None  # type: ignore[assignment]
        return result

    async def complete_job(self, claimed: ClaimedIndexJob, chunks: list) -> None:
        self.completed = chunks

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> None:
        self.failed.append(error_code)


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
    worker = DocumentIndexWorker(repository, _Embedding(), parser=_Parser())  # type: ignore[arg-type]

    assert await worker.run_once()
    assert [chunk.ordinal for chunk in repository.completed] == [0, 1]
    assert all(chunk.chunk_id.startswith("chunk_") for chunk in repository.completed)
    assert not await worker.run_once()
