"""单进程、持久化任务驱动的 Haystack 文档索引 Worker。"""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from haystack import AsyncPipeline
from haystack_integrations.document_stores.pgvector import PgvectorDocumentStore

from knowsphere_rag.domain.documents import ClaimedIndexJob


class IndexingRepository(Protocol):
    async def claim_next_job(
        self, worker_id: str, lease_seconds: float, max_attempts: int
    ) -> ClaimedIndexJob | None: ...

    async def renew_lease(
        self, claimed: ClaimedIndexJob, worker_id: str, lease_seconds: float
    ) -> bool: ...

    async def complete_job(self, claimed: ClaimedIndexJob, chunk_count: int) -> bool: ...

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> bool: ...


class IndexingPipelineFactory(Protocol):
    document_store: PgvectorDocumentStore

    def indexing_pipeline(
        self, profile_id: str, profile_version: int, index_config: dict[str, Any]
    ) -> AsyncPipeline: ...


class DocumentIndexWorker:
    def __init__(
        self,
        repository: IndexingRepository,
        pipelines: IndexingPipelineFactory,
        *,
        worker_id: str = "indexing",
        lease_seconds: float = 60,
        lease_renew_interval_seconds: float = 20,
        max_attempts: int = 3,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._repository = repository
        self._pipelines = pipelines
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._lease_renew_interval_seconds = lease_renew_interval_seconds
        self._max_attempts = max_attempts
        self._clock = clock or time.monotonic

    async def run_once(self) -> bool:
        claimed = await self._repository.claim_next_job(
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
            max_attempts=self._max_attempts,
        )
        if claimed is None:
            return False
        lease_lost = asyncio.Event()
        renewal_task = asyncio.create_task(self._renew_lease(claimed, lease_lost))
        try:
            chunk_count = await self._index(claimed)
            if lease_lost.is_set():
                await self._cleanup_after_lease_loss(claimed)
                return True
            completed = await self._repository.complete_job(claimed, chunk_count)
            if completed is False:
                await self._cleanup_after_lease_loss(claimed)
                return True
            await self._cleanup_superseded_versions(claimed)
        except Exception as exc:
            if lease_lost.is_set():
                await self._cleanup_after_lease_loss(claimed)
                return True
            failed = await self._repository.fail_job(claimed, _error_code(exc))
            if failed is False:
                await self._cleanup_after_lease_loss(claimed)
                return True
            await self._cleanup_failed_version(claimed)
        finally:
            renewal_task.cancel()
            with suppress(asyncio.CancelledError):
                await renewal_task
        return True

    async def _renew_lease(
        self, claimed: ClaimedIndexJob, lease_lost: asyncio.Event
    ) -> None:
        interval = min(self._lease_renew_interval_seconds, self._lease_seconds / 2)
        deadline = self._clock() + self._lease_seconds
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                lease_lost.set()
                return
            await asyncio.sleep(min(max(0, interval), remaining))
            if self._clock() >= deadline:
                lease_lost.set()
                return
            try:
                renewed = await self._repository.renew_lease(
                    claimed,
                    worker_id=self._worker_id,
                    lease_seconds=self._lease_seconds,
                )
            except Exception:
                # 短暂续租失败允许重试；本地截止时间到达后必须放弃发布。
                continue
            if not renewed:
                lease_lost.set()
                return
            deadline = self._clock() + self._lease_seconds

    async def _index(self, claimed: ClaimedIndexJob) -> int:
        profile = claimed.index_version.rag_profile
        pipeline = self._pipelines.indexing_pipeline(
            profile.profile_id, profile.version, claimed.index_config
        )
        metadata = {
            "knowledge_base_id": claimed.document.knowledge_base_id,
            "knowledge_base_index_version": claimed.index_version.knowledge_base_index_version,
            "document_id": claimed.document.document_id,
            "document_index_version": claimed.index_version.version,
            "source_filename": claimed.document.filename,
            "metadata": claimed.document.metadata,
        }
        if claimed.job.claim_token:
            metadata["index_claim_token"] = claimed.job.claim_token
        result = await pipeline.run_async(
            data={
                "file_router": {"sources": [Path(claimed.document.storage_path)]},
                "metadata": metadata,
            },
            include_outputs_from={"writer"},
        )
        count = int(result["writer"]["documents_written"])
        if count < 1:
            raise ValueError("文档未生成可索引 Chunk")
        return count

    async def _cleanup_after_lease_loss(self, claimed: ClaimedIndexJob) -> None:
        # 没有 fencing token 时无法区分新 owner 的同版本向量，宁可留下不可见半成品。
        if claimed.job.claim_token:
            await self._cleanup_failed_version(claimed)

    async def _cleanup_failed_version(self, claimed: ClaimedIndexJob) -> None:
        conditions = [
            {"field": "meta.document_id", "operator": "==", "value": claimed.document.document_id},
            {
                "field": "meta.document_index_version",
                "operator": "==",
                "value": claimed.index_version.version,
            },
        ]
        if claimed.job.claim_token:
            conditions.append(
                {
                    "field": "meta.index_claim_token",
                    "operator": "==",
                    "value": claimed.job.claim_token,
                }
            )
        filters = {
            "operator": "AND",
            "conditions": conditions,
        }
        try:
            documents = await self._pipelines.document_store.filter_documents_async(filters=filters)
            if documents:
                await self._pipelines.document_store.delete_documents_async(
                    [document.id for document in documents]
                )
        except Exception:
            # 保留原始索引失败语义；残留失败版本不可见，后续可补偿清理。
            return

    async def _cleanup_superseded_versions(self, claimed: ClaimedIndexJob) -> None:
        filters = {
            "operator": "AND",
            "conditions": [
                {"field": "meta.document_id", "operator": "==", "value": claimed.document.document_id},
                {
                    "field": "meta.document_index_version",
                    "operator": "!=",
                    "value": claimed.index_version.version,
                },
            ],
        }
        try:
            documents = await self._pipelines.document_store.filter_documents_async(filters=filters)
            older_documents = [
                document
                for document in documents
                if isinstance(document.meta.get("document_index_version"), int)
                and document.meta["document_index_version"] < claimed.index_version.version
            ]
            if older_documents:
                await self._pipelines.document_store.delete_documents_async(
                    [document.id for document in older_documents]
                )
        except Exception:
            # 活动版本已切换；旧版本不可见，清理失败不回滚成功任务。
            return


def _error_code(error: Exception) -> str:
    text = f"{type(error).__name__}: {error}".lower()
    if "embed" in text or "openai" in text:
        return "EMBEDDING_FAILED"
    if "convert" in text or "document" in text or "file" in text:
        return "DOCUMENT_PARSE_FAILED"
    return "INDEXING_FAILED"
