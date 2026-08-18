"""以单 Worker 轮询 rag.index_job 的独立进程入口。"""

from __future__ import annotations

import asyncio

from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


async def run() -> None:
    settings = load_settings()
    pipelines = HaystackPipelineFactory(
        create_haystack_document_store(settings.database), settings.models
    )
    worker = DocumentIndexWorker(PostgresDocumentRepository(settings.database), pipelines)
    while True:
        handled = await worker.run_once()
        if not handled:
            await asyncio.sleep(settings.indexing.worker_poll_seconds)


if __name__ == "__main__":
    asyncio.run(run())
