"""单进程、持久化任务驱动的 Haystack 文档索引 Worker。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from haystack import AsyncPipeline
from haystack_integrations.document_stores.pgvector import PgvectorDocumentStore

from knowsphere_rag.domain.documents import ClaimedIndexJob


class IndexingRepository(Protocol):
    async def claim_next_job(self) -> ClaimedIndexJob | None: ...

    async def complete_job(self, claimed: ClaimedIndexJob, chunk_count: int) -> None: ...

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> None: ...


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
    ) -> None:
        self._repository = repository
        self._pipelines = pipelines

    async def run_once(self) -> bool:
        claimed = await self._repository.claim_next_job()
        if claimed is None:
            return False
        try:
            chunk_count = await self._index(claimed)
            await self._repository.complete_job(claimed, chunk_count)
            await self._cleanup_superseded_versions(claimed)
        except Exception as exc:
            await self._cleanup_failed_version(claimed)
            await self._repository.fail_job(claimed, _error_code(exc))
        return True

    async def _index(self, claimed: ClaimedIndexJob) -> int:
        profile = claimed.index_version.rag_profile
        pipeline = self._pipelines.indexing_pipeline(
            profile.profile_id, profile.version, claimed.index_config
        )
        result = await pipeline.run_async(
            data={
                "file_router": {"sources": [Path(claimed.document.storage_path)]},
                "metadata": {
                    "knowledge_base_id": claimed.document.knowledge_base_id,
                    "knowledge_base_index_version": claimed.index_version.knowledge_base_index_version,
                    "document_id": claimed.document.document_id,
                    "document_index_version": claimed.index_version.version,
                    "source_filename": claimed.document.filename,
                    "metadata": claimed.document.metadata,
                },
            },
            include_outputs_from={"writer"},
        )
        count = int(result["writer"]["documents_written"])
        if count < 1:
            raise ValueError("文档未生成可索引 Chunk")
        return count

    async def _cleanup_failed_version(self, claimed: ClaimedIndexJob) -> None:
        filters = {
            "operator": "AND",
            "conditions": [
                {"field": "meta.document_id", "operator": "==", "value": claimed.document.document_id},
                {
                    "field": "meta.document_index_version",
                    "operator": "==",
                    "value": claimed.index_version.version,
                },
            ],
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
            if documents:
                await self._pipelines.document_store.delete_documents_async(
                    [document.id for document in documents]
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
