from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.domain.documents import ClaimedIndexJob, Document, DocumentIndexVersion, IndexJob
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    RagProfileReference,
)


PROFILE = RagProfileReference(DEFAULT_RAG_PROFILE_ID, DEFAULT_RAG_PROFILE_VERSION)


class _Repository:
    def __init__(
        self,
        claimed: ClaimedIndexJob,
        *,
        renew_result: bool = True,
        raise_renew_once: bool = False,
        raise_renew_always: bool = False,
    ) -> None:
        self.claimed = claimed
        self.renew_result = renew_result
        self.raise_renew_once = raise_renew_once
        self.raise_renew_always = raise_renew_always
        self.claim_args: tuple[str, float, int] | None = None
        self.renewed: list[str] = []
        self.completed = False

    async def claim_next_job(
        self, *, worker_id: str, lease_seconds: float, max_attempts: int
    ) -> ClaimedIndexJob | None:
        self.claim_args = (worker_id, lease_seconds, max_attempts)
        claimed, self.claimed = self.claimed, None  # type: ignore[assignment]
        return claimed

    async def renew_lease(
        self, claimed: ClaimedIndexJob, *, worker_id: str, lease_seconds: float
    ) -> bool:
        self.renewed.append(worker_id)
        if self.raise_renew_always or (self.raise_renew_once and len(self.renewed) == 1):
            raise RuntimeError("temporary database outage")
        return self.renew_result

    async def complete_job(self, claimed: ClaimedIndexJob, chunk_count: int) -> bool:
        self.completed = True
        return True


class _Pipeline:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def run_async(self, *, data, include_outputs_from):
        self.started.set()
        await self.release.wait()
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


class _Pipelines:
    def __init__(self, pipeline: _Pipeline) -> None:
        self.pipeline = pipeline
        self.document_store = _Store()

    def indexing_pipeline(self, profile_id, profile_version, index_config):
        return self.pipeline


def _claimed() -> ClaimedIndexJob:
    now = datetime.now(UTC)
    document = Document(
        document_id="doc_lease",
        knowledge_base_id="kb_lease",
        filename="guide.txt",
        media_type="text/plain",
        content_hash="a" * 64,
        storage_path="unused",
        rag_profile=PROFILE,
        status="queued",
        active_index_version=None,
        metadata={},
        created_at=now,
        updated_at=now,
    )
    return ClaimedIndexJob(
        job=IndexJob(
            "job_lease", document.document_id, 1, "running", claim_token="claim-test"
        ),
        document=document,
        index_version=DocumentIndexVersion(
            document.document_id, 1, PROFILE, document.content_hash, "queued", None
        ),
        index_config={},
    )


async def test_worker_renews_lease_while_pipeline_is_running() -> None:
    repository = _Repository(_claimed())
    pipeline = _Pipeline()
    worker = DocumentIndexWorker(
        repository,
        _Pipelines(pipeline),  # type: ignore[arg-type]
        worker_id="worker-a",
        lease_seconds=30,
        lease_renew_interval_seconds=0,
        max_attempts=3,
    )

    task = asyncio.create_task(worker.run_once())
    await pipeline.started.wait()
    for _ in range(20):
        if repository.renewed:
            break
        await asyncio.sleep(0)
    pipeline.release.set()

    assert await task is True
    assert repository.claim_args == ("worker-a", 30, 3)
    assert repository.renewed
    assert set(repository.renewed) == {"worker-a"}
    assert repository.completed is True


async def test_worker_does_not_finalize_after_lease_is_lost() -> None:
    repository = _Repository(_claimed(), renew_result=False)
    pipeline = _Pipeline()
    worker = DocumentIndexWorker(
        repository,
        _Pipelines(pipeline),  # type: ignore[arg-type]
        worker_id="worker-a",
        lease_seconds=30,
        lease_renew_interval_seconds=0,
        max_attempts=3,
    )

    task = asyncio.create_task(worker.run_once())
    await pipeline.started.wait()
    for _ in range(20):
        if repository.renewed:
            break
        await asyncio.sleep(0)
    pipeline.release.set()

    assert await task is True
    assert repository.renewed
    assert repository.completed is False


async def test_worker_loss_cleanup_is_fenced_to_the_old_claim_token() -> None:
    repository = _Repository(_claimed(), renew_result=False)
    pipeline = _Pipeline()
    pipelines = _Pipelines(pipeline)
    pipelines.document_store = _Store([type("Chunk", (), {"id": "old-chunk"})()])
    worker = DocumentIndexWorker(
        repository,
        pipelines,  # type: ignore[arg-type]
        worker_id="worker-a",
        lease_seconds=30,
        lease_renew_interval_seconds=0,
        max_attempts=3,
    )

    task = asyncio.create_task(worker.run_once())
    await pipeline.started.wait()
    for _ in range(20):
        if repository.renewed:
            break
        await asyncio.sleep(0)
    pipeline.release.set()

    assert await task is True
    assert pipelines.document_store.filters[-1]["conditions"][-1] == {
        "field": "meta.index_claim_token",
        "operator": "==",
        "value": "claim-test",
    }
    assert pipelines.document_store.deleted == ["old-chunk"]


async def test_worker_treats_renewal_exception_then_lost_fence_as_non_publishable() -> None:
    repository = _Repository(_claimed(), renew_result=False, raise_renew_once=True)
    pipeline = _Pipeline()
    worker = DocumentIndexWorker(
        repository,
        _Pipelines(pipeline),  # type: ignore[arg-type]
        worker_id="worker-a",
        lease_seconds=30,
        lease_renew_interval_seconds=0,
        max_attempts=3,
    )

    task = asyncio.create_task(worker.run_once())
    await pipeline.started.wait()
    for _ in range(30):
        if len(repository.renewed) >= 2:
            break
        await asyncio.sleep(0)
    pipeline.release.set()

    assert await task is True
    assert len(repository.renewed) >= 2
    assert repository.completed is False


async def test_worker_stops_after_continuous_renewal_errors_reach_local_deadline() -> None:
    repository = _Repository(_claimed(), raise_renew_always=True)
    pipeline = _Pipeline()
    worker = DocumentIndexWorker(
        repository,
        _Pipelines(pipeline),  # type: ignore[arg-type]
        worker_id="worker-a",
        lease_seconds=0.001,
        lease_renew_interval_seconds=0,
        max_attempts=3,
    )

    task = asyncio.create_task(worker.run_once())
    await pipeline.started.wait()
    await asyncio.sleep(0.01)
    pipeline.release.set()

    assert await task is True
    assert repository.renewed
    assert repository.completed is False


async def test_superseded_cleanup_never_deletes_a_newer_index_version() -> None:
    claimed = _claimed()
    repository = _Repository(claimed)
    pipeline = _Pipeline()
    pipelines = _Pipelines(pipeline)
    older = type("Chunk", (), {"id": "older", "meta": {"document_index_version": 0}})()
    newer = type("Chunk", (), {"id": "newer", "meta": {"document_index_version": 2}})()
    malformed = type("Chunk", (), {"id": "malformed", "meta": {}})()
    pipelines.document_store = _Store([older, newer, malformed])
    worker = DocumentIndexWorker(repository, pipelines)  # type: ignore[arg-type]

    await worker._cleanup_superseded_versions(claimed)

    assert pipelines.document_store.deleted == ["older"]
