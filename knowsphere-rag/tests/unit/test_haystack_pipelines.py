from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

from haystack import Document
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage

from knowsphere_rag.bootstrap.config import (
    DatabaseSettings,
    ModelEndpointSettings,
    ModelSettings,
)
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


def _embedding_response(count: int) -> CreateEmbeddingResponse:
    return CreateEmbeddingResponse(
        data=[
            Embedding(embedding=[float(index), 1.0, 0.0], index=index, object="embedding")
            for index in range(count)
        ],
        model="local-embedding",
        object="list",
        usage=Usage(prompt_tokens=count, total_tokens=count),
    )


def _factory() -> HaystackPipelineFactory:
    models = ModelSettings(
        embedding=ModelEndpointSettings(base_url="http://embedding", model="local-embedding")
    )
    return HaystackPipelineFactory(create_haystack_document_store(DatabaseSettings()), models)


async def test_indexing_pipeline_converts_splits_embeds_title_and_writes(tmp_path: Path) -> None:
    source = tmp_path / "service-guide.txt"
    source.write_text("one two three four five six", encoding="utf-8")
    factory = _factory()
    pipeline = factory.indexing_pipeline(
        "profile_test", 1, {"chunk_size": 3, "chunk_overlap": 1}
    )
    embedder = pipeline.get_component("document_embedder")

    async def embed(*, model, input, **kwargs):
        assert all(text.startswith("service-guide\n") for text in input)
        return _embedding_response(len(input))

    embedder.async_client.embeddings.create = AsyncMock(side_effect=embed)
    written: list[Document] = []

    async def write_documents_async(*, documents, policy):
        written.extend(documents)
        return len(documents)

    factory.document_store.write_documents_async = write_documents_async
    result = await pipeline.run_async(
        data={
            "file_router": {"sources": [source]},
            "metadata": {
                "knowledge_base_id": "kb_test",
                "knowledge_base_index_version": 2,
                "document_id": "doc_test",
                "document_index_version": 3,
                "source_filename": source.name,
                "metadata": {"city": "A"},
            },
        },
        include_outputs_from={"writer"},
    )

    assert result["writer"]["documents_written"] == 3
    assert [document.meta["ordinal"] for document in written] == [0, 1, 2]
    assert all(document.meta["document_version_key"] == "doc_test:3" for document in written)
    assert all(document.embedding for document in written)
    assert factory.indexing_pipeline("profile_test", 1, {}) is pipeline


async def test_retrieval_pipeline_embeds_filters_and_degrades_without_reranker() -> None:
    factory = _factory()
    pipeline = factory.retrieval_pipeline("profile_test", 1)
    query_embedder = pipeline.get_component("query_embedder")
    query_embedder.async_client.embeddings.create = AsyncMock(return_value=_embedding_response(1))
    factory.document_store._embedding_retrieval_async = AsyncMock(
        return_value=[
            Document(
                id="chunk_a",
                content="evidence",
                meta={"document_id": "doc_a"},
                score=0.9,
            )
        ]
    )
    filters = {"field": "meta.knowledge_base_id", "operator": "==", "value": "kb_test"}

    result = await pipeline.run_async(
        data={
            "query_rewrite": {"query": "question", "enabled": False},
            "retriever": {"filters": filters, "top_k": 5},
            "score_filter": {"min_score": 0.5},
            "reranker": {"enabled": True, "required": False, "top_k": 3},
        },
        include_outputs_from={"query_rewrite", "query_embedder", "score_filter", "reranker"},
    )

    assert result["query_rewrite"]["fallback_reason"] == "disabled"
    assert result["reranker"]["degraded"] is True
    assert [document.id for document in result["reranker"]["documents"]] == ["chunk_a"]
    assert factory.document_store._embedding_retrieval_async.await_args.kwargs["filters"] == filters
    assert factory.retrieval_pipeline("profile_test", 1) is pipeline
