"""以单 Worker 轮询 rag.index_job 的独立进程入口。"""

from __future__ import annotations

import asyncio

import httpx

from knowsphere_rag.application.indexing_worker import DocumentIndexWorker
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.model_clients import EmbeddingClient


async def run() -> None:
    settings = load_settings()
    async with httpx.AsyncClient() as client:
        worker = DocumentIndexWorker(
            PostgresDocumentRepository(settings.database),
            EmbeddingClient(settings.models.embedding, settings.models, client),
        )
        while True:
            handled = await worker.run_once()
            if not handled:
                await asyncio.sleep(settings.indexing.worker_poll_seconds)


if __name__ == "__main__":
    asyncio.run(run())
