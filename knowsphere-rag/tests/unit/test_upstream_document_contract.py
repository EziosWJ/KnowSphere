from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx

from knowsphere_rag.application.documents import DocumentService
from knowsphere_rag.application.documents import DocumentConflictError
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.domain.documents import DocumentSubmission
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.main import create_app


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


class _Repository:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.knowledge_base = KnowledgeBase(
            knowledge_base_id="kb_upstream",
            name="上游文档测试库",
            description=None,
            status="enabled",
            default_rag_profile=PROFILE,
            created_at=now,
            updated_at=now,
        )
        self.submission: DocumentSubmission | None = None
        self.create_calls = 0

    async def get_knowledge_base(self, knowledge_base_id: str) -> KnowledgeBase | None:
        return self.knowledge_base if knowledge_base_id == "kb_upstream" else None

    async def create_or_reuse(
        self, submission: DocumentSubmission, *, idempotency_key: str | None
    ) -> DocumentSubmission:
        self.create_calls += 1
        if self.submission is not None:
            if self.submission.document.content_hash != submission.document.content_hash:
                raise DocumentConflictError("同一幂等键对应的内容不同")
            return DocumentSubmission(
                document=self.submission.document,
                index_version=self.submission.index_version,
                job=self.submission.job,
                created=False,
            )
        self.submission = submission
        return submission


async def test_upload_accepts_upstream_document_id_and_does_not_duplicate_job(tmp_path: Path) -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = DocumentService(
        _Repository(), LocalDocumentStorage(tmp_path), max_upload_bytes=1024
    )
    request = {
        "headers": {"X-API-Key": "test-key", "Idempotency-Key": "upload-retry-1"},
        "files": {"file": ("guide.md", b"# Guide\n", "text/markdown")},
        "data": {
            "document_id": "doc_upstream_01J5P1D5DOC000000000000",
            "metadata": '{"source":"fixture"}',
        },
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post(
            "/v1/knowledge-bases/kb_upstream/documents", **request
        )
        reused = await client.post(
            "/v1/knowledge-bases/kb_upstream/documents", **request
        )

    assert created.status_code == 201
    assert created.json()["document_id"] == "doc_upstream_01J5P1D5DOC000000000000"
    assert created.json()["index_job"]["status"] == "queued"
    assert reused.status_code == 200
    assert reused.json()["document_id"] == created.json()["document_id"]


async def test_upload_same_idempotency_key_with_different_content_is_conflict(tmp_path: Path) -> None:
    repository = _Repository()
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = DocumentService(
        repository, LocalDocumentStorage(tmp_path), max_upload_bytes=1024
    )
    common = {
        "headers": {"X-API-Key": "test-key", "Idempotency-Key": "upload-retry-1"},
        "data": {
            "document_id": "doc_conflict_01J5P1D5DOC000000000000",
            "metadata": '{"source":"fixture"}',
        },
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post(
            "/v1/knowledge-bases/kb_upstream/documents",
            files={"file": ("guide.md", b"# first\n", "text/markdown")},
            **common,
        )
        conflict = await client.post(
            "/v1/knowledge-bases/kb_upstream/documents",
            files={"file": ("guide.md", b"# other\n", "text/markdown")},
            **common,
        )

    assert created.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "DOCUMENT_CONFLICT"
    assert repository.create_calls == 2


async def test_streaming_submission_reads_bounded_chunks(tmp_path: Path) -> None:
    repository = _Repository()
    service = DocumentService(repository, LocalDocumentStorage(tmp_path), max_upload_bytes=1024)

    class GuardedStream:
        def __init__(self) -> None:
            self.content = b"# streamed"
            self.offset = 0
            self.read_sizes: list[int] = []

        def read(self, size: int = -1) -> bytes:
            if size < 0:
                raise AssertionError("stream must not be read without a bound")
            self.read_sizes.append(size)
            if self.offset >= len(self.content):
                return b""
            chunk = self.content[self.offset : self.offset + size]
            self.offset += len(chunk)
            return chunk

    stream = GuardedStream()
    submission = await service.submit_stream(
        knowledge_base_id="kb_upstream",
        filename="guide.md",
        stream=stream,
        metadata={},
        idempotency_key="stream-1",
        document_id="doc_stream_01J5P1D5DOC000000000000",
    )

    assert submission.document.document_id == "doc_stream_01J5P1D5DOC000000000000"
    assert submission.document.content_hash
    assert stream.read_sizes
    assert all(size > 0 for size in stream.read_sizes)
