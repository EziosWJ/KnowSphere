"""以单 Worker 轮询 rag.index_job 的独立进程入口。"""

from __future__ import annotations

import asyncio
from contextlib import suppress

from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.infrastructure.worker_heartbeat import PostgresWorkerHeartbeat
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


async def run() -> None:
    settings = load_settings()
    pipelines = HaystackPipelineFactory(
        create_haystack_document_store(settings.database), settings.models
    )
    worker = DocumentIndexWorker(
        PostgresDocumentRepository(settings.database),
        pipelines,
        worker_id=f"{settings.indexing.worker_name}:{new_prefixed_ulid('worker_')}",
        lease_seconds=settings.indexing.worker_lease_seconds,
        lease_renew_interval_seconds=settings.indexing.worker_lease_renew_interval_seconds,
        max_attempts=settings.indexing.worker_max_attempts,
    )
    heartbeat = PostgresWorkerHeartbeat(
        settings.database,
        worker_name=settings.indexing.worker_name,
        timeout_seconds=settings.indexing.worker_heartbeat_timeout_seconds,
    )
    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(
            heartbeat,
            interval_seconds=min(
                settings.indexing.worker_poll_seconds,
                settings.indexing.worker_heartbeat_timeout_seconds / 3,
            ),
        )
    )
    try:
        while True:
            handled = await worker.run_once()
            if not handled:
                await asyncio.sleep(settings.indexing.worker_poll_seconds)
    finally:
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task


async def _heartbeat_loop(heartbeat: PostgresWorkerHeartbeat, *, interval_seconds: float) -> None:
    while True:
        try:
            await heartbeat.beat()
        except Exception:
            # 心跳写入失败不能伪造 Worker 成功；API 会在超时后报告不可用。
            pass
        await asyncio.sleep(max(0.1, interval_seconds))


if __name__ == "__main__":
    asyncio.run(run())
