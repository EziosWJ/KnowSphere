from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from haystack import Document

from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.application.unavailable_models import ConfiguredReranker
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


FIXTURE = Path(__file__).parents[1] / "fixtures/industries/veterans-service/service-guide.md"


class _StaticRetrieval:
    def __init__(self, document: Document) -> None:
        self._document = document

    async def retrieve(self, **kwargs) -> RetrievalResult:
        return RetrievalResult(
            status="sufficient",
            candidates=[
                RetrievalCandidate(
                    chunk_id=self._document.id,
                    document_id=str(self._document.meta["document_id"]),
                    content=self._document.content or "",
                    metadata=dict(self._document.meta),
                    vector_score=float(self._document.meta["vector_score"]),
                    rerank_score=float(self._document.score or 0.0),
                )
            ],
            reranker_degraded=False,
            debug=None,
        )


@pytest.mark.real_models
async def test_configured_real_models_run_index_retrieval_rerank_and_answer_pipeline() -> None:
    if os.environ.get("RUN_RAG_REAL_MODEL_TESTS") != "1":
        pytest.skip("仅在显式设置 RUN_RAG_REAL_MODEL_TESTS=1 时调用真实模型")

    settings = load_settings()
    missing = [
        name
        for name, endpoint in (
            ("embedding", settings.models.embedding),
            ("reranker", settings.models.reranker),
            ("chat", settings.models.chat),
        )
        if not endpoint.base_url or not endpoint.model
    ]
    if missing:
        pytest.fail(f"真实模型检查缺少配置：{', '.join(missing)}")

    factory = HaystackPipelineFactory(
        create_haystack_document_store(settings.database),
        settings.models,
        reranker=ConfiguredReranker(settings.models.reranker, settings.models),
    )
    stored: list[Document] = []

    async def write_documents_async(*, documents, policy) -> int:
        stored.extend(documents)
        return len(documents)

    factory.document_store.write_documents_async = write_documents_async
    indexing = factory.indexing_pipeline(
        "profile_real_models", 1, {"chunk_size": 300, "chunk_overlap": 30}
    )
    await indexing.run_async(
        data={
            "file_router": {"sources": [FIXTURE]},
            "metadata": {
                "knowledge_base_id": "kb_real_models",
                "knowledge_base_index_version": 1,
                "document_id": "doc_real_models",
                "document_index_version": 1,
                "source_filename": FIXTURE.name,
                "metadata": {"purpose": "controlled-real-model-check"},
            },
        }
    )
    assert stored and len(stored[0].embedding or []) == 1024

    async def retrieve_documents(**kwargs) -> list[Document]:
        return [replace(stored[0], score=0.9)]

    factory.document_store._embedding_retrieval_async = retrieve_documents
    retrieval = factory.retrieval_pipeline("profile_real_models", 1)
    retrieval_result = await retrieval.run_async(
        data={
            "query_rewrite": {"query": "办理需要准备哪些材料", "enabled": False},
            "retriever": {"filters": {}, "top_k": 3},
            "score_filter": {"min_score": 0.5},
            "reranker": {"enabled": True, "required": True, "top_k": 1},
        },
        include_outputs_from={"reranker"},
    )
    reranked = retrieval_result["reranker"]["documents"]
    assert len(reranked) == 1 and reranked[0].score is not None

    reranked[0].meta["vector_score"] = 0.9
    answer = await ChatService(
        _StaticRetrieval(reranked[0]),
        factory,
        insufficient_answer="资料不足",
    ).answer(
        request_id="req_real_models",
        query="办理需要准备哪些材料",
        knowledge_base_ids=["kb_real_models"],
        metadata_filter={},
        debug=False,
    )
    assert answer.status == "answered"
    assert answer.answer.strip()
