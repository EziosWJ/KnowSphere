"""FastAPI 应用入口。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from knowsphere_rag.api.errors import (
    ApiError,
    handle_api_error,
    handle_unexpected_error,
    handle_validation_error,
)
from knowsphere_rag.api.capabilities import router as capabilities_router
from knowsphere_rag.api.documents import job_router as index_jobs_router
from knowsphere_rag.api.documents import router as documents_router
from knowsphere_rag.api.chat import router as chat_router
from knowsphere_rag.api.chat_stream import router as chat_stream_router
from knowsphere_rag.api.knowledge_bases import router as knowledge_bases_router
from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.application.capabilities import CapabilityChecker
from knowsphere_rag.application.chat_stream import ChatStreamService
from knowsphere_rag.api.retrieval import router as retrieval_router
from knowsphere_rag.application.documents import DocumentService
from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.application.unavailable_models import (
    ConfiguredReranker,
)
from knowsphere_rag.api.request_id import RequestIdMiddleware
from knowsphere_rag.application.knowledge_bases import KnowledgeBaseService
from knowsphere_rag.bootstrap.config import Settings, load_settings
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository
from knowsphere_rag.infrastructure.document_repository import PostgresDocumentRepository
from knowsphere_rag.infrastructure.document_storage import LocalDocumentStorage
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.infrastructure.retrieval_repository import PostgresRetrievalRepository
from knowsphere_rag.infrastructure.readiness import ReadinessChecker
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or load_settings()
    app = FastAPI(title="KnowSphere RAG", version="0.1.0")
    app.state.settings = resolved_settings
    app.state.readiness_checker = ReadinessChecker(resolved_settings)
    app.state.capability_checker = CapabilityChecker(
        resolved_settings,
        readiness_checker=app.state.readiness_checker,
    )
    document_store = create_haystack_document_store(resolved_settings.database)
    app.state.knowledge_base_service = KnowledgeBaseService(
        PostgresKnowledgeBaseRepository(resolved_settings.database)
    )
    app.state.document_service = DocumentService(
        PostgresDocumentRepository(resolved_settings.database),
        LocalDocumentStorage(resolved_settings.indexing.storage_dir),
        max_upload_bytes=resolved_settings.indexing.max_upload_bytes,
        chunk_store=document_store,
    )
    reranker = (
        ConfiguredReranker(resolved_settings.models.reranker, resolved_settings.models)
        if resolved_settings.models.reranker.base_url
        else None
    )
    pipeline_factory = HaystackPipelineFactory(
        document_store,
        resolved_settings.models,
        reranker=reranker,
    )
    app.state.pipeline_factory = pipeline_factory
    retrieval_repository = PostgresRetrievalRepository(resolved_settings.database)
    app.state.retrieval_service = RetrievalService(
        retrieval_repository, pipeline_factory, trace_recorder=retrieval_repository
    )
    app.state.chat_service = ChatService(
        app.state.retrieval_service,
        pipeline_factory,
        insufficient_answer="根据当前检索到的资料，暂无法给出可靠答案。",
        request_budget_seconds=resolved_settings.request.budget_seconds,
        cleanup_margin_seconds=resolved_settings.request.cleanup_margin_seconds,
        model_stage_timeout_seconds=resolved_settings.models.timeout_seconds,
    )
    app.state.chat_stream_service = ChatStreamService(
        app.state.retrieval_service,
        pipeline_factory,
        insufficient_answer="根据当前检索到的资料，暂无法给出可靠答案。",
    )
    app.add_middleware(RequestIdMiddleware)

    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)

    @app.get("/health", tags=["operations"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": resolved_settings.service.name}

    @app.get("/ready", tags=["operations"])
    async def ready() -> JSONResponse:
        is_ready, checks = await app.state.readiness_checker.check()
        payload: dict[str, Any] = {
            "status": "ready" if is_ready else "not_ready",
            "checks": checks,
        }
        return JSONResponse(payload, status_code=200 if is_ready else 503)

    app.include_router(knowledge_bases_router)
    app.include_router(capabilities_router)
    app.include_router(documents_router)
    app.include_router(index_jobs_router)
    app.include_router(retrieval_router)
    app.include_router(chat_router)
    app.include_router(chat_stream_router)
    return app


app = create_app()
