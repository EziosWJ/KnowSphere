"""按不可变 RAG Profile 缓存 Haystack AsyncPipeline。"""

from __future__ import annotations

from typing import Any

import httpx
from haystack import AsyncPipeline
from haystack.components.converters import (
    DOCXToDocument,
    MarkdownToDocument,
    PyPDFToDocument,
    TextFileToDocument,
)
from haystack.components.embedders import OpenAIDocumentEmbedder, OpenAITextEmbedder
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.components.preprocessors import DocumentSplitter
from haystack.components.routers import FileTypeRouter
from haystack.components.writers import DocumentWriter
from haystack.utils import Secret
from haystack_integrations.components.retrievers.pgvector import PgvectorEmbeddingRetriever
from haystack_integrations.document_stores.pgvector import PgvectorDocumentStore

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings
from knowsphere_rag.pipelines.components import (
    IndexMetadataComponent,
    ConditionalChatGenerator,
    EvidenceGateComponent,
    CitationValidator,
    AnswerPromptComponent,
    AsyncCompatibleComponent,
    AsyncDocumentJoiner,
    ContextComponent,
    QueryRewriteComponent,
    RetrievalComponent,
    UnavailableChatGenerator,
    RerankComponent,
    TokenWindowSplitter,
    VectorScoreFilter,
)


SUPPORTED_MIME_TYPES = [
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/plain",
    "text/markdown",
]


def _openai_base_url(endpoint: ModelEndpointSettings) -> str:
    if not endpoint.base_url:
        raise ValueError("模型未配置 base_url")
    base_url = endpoint.base_url.rstrip("/")
    return base_url if base_url.endswith("/v1") else f"{base_url}/v1"


def _openai_component_kwargs(
    endpoint: ModelEndpointSettings,
    settings: ModelSettings,
    http_transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
    *,
    max_retries: int | None = None,
) -> dict[str, Any]:
    if not endpoint.model:
        raise ValueError("模型未配置 model")
    http_client_kwargs: dict[str, Any] = {
        "limits": httpx.Limits(
            max_connections=endpoint.max_concurrency,
            max_keepalive_connections=endpoint.max_concurrency,
        )
    }
    if http_transport is not None:
        http_client_kwargs["transport"] = http_transport
    return {
        "api_key": Secret.from_token(endpoint.api_key or "not-required"),
        "model": endpoint.model,
        "api_base_url": _openai_base_url(endpoint),
        "timeout": settings.timeout_seconds,
        "max_retries": endpoint.max_retries if max_retries is None else max_retries,
        "http_client_kwargs": http_client_kwargs,
    }


class HaystackPipelineFactory:
    def __init__(
        self,
        document_store: PgvectorDocumentStore,
        model_settings: ModelSettings,
        *,
        reranker: Any | None = None,
        http_transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.document_store = document_store
        self._models = model_settings
        self._reranker = reranker
        self._http_transport = http_transport
        self._indexing: dict[tuple[str, int], AsyncPipeline] = {}
        self._retrieval: dict[tuple[str, int], AsyncPipeline] = {}
        self._answer: AsyncPipeline | None = None

    def indexing_pipeline(
        self, profile_id: str, profile_version: int, index_config: dict[str, Any]
    ) -> AsyncPipeline:
        key = (profile_id, profile_version)
        if key not in self._indexing:
            self._indexing[key] = self._build_indexing(index_config)
        return self._indexing[key]

    def retrieval_pipeline(
        self, profile_id: str, profile_version: int
    ) -> AsyncPipeline:
        key = (profile_id, profile_version)
        if key not in self._retrieval:
            self._retrieval[key] = self._build_retrieval()
        return self._retrieval[key]

    def answer_pipeline(self, retrieval_service: Any) -> AsyncPipeline:
        if self._answer is None:
            self._answer = self._build_answer(retrieval_service)
        return self._answer

    def _build_indexing(self, config: dict[str, Any]) -> AsyncPipeline:
        embedding = self._models.embedding
        pipeline = AsyncPipeline()
        pipeline.add_component(
            "file_router",
            AsyncCompatibleComponent(FileTypeRouter(SUPPORTED_MIME_TYPES, raise_on_failure=True)),
        )
        pipeline.add_component("pdf_converter", AsyncCompatibleComponent(PyPDFToDocument()))
        pipeline.add_component("docx_converter", AsyncCompatibleComponent(DOCXToDocument()))
        pipeline.add_component("text_converter", AsyncCompatibleComponent(TextFileToDocument()))
        pipeline.add_component("markdown_converter", AsyncCompatibleComponent(MarkdownToDocument()))
        pipeline.add_component("document_joiner", AsyncDocumentJoiner())
        pipeline.add_component(
            "splitter",
            AsyncCompatibleComponent(
                DocumentSplitter(
                    split_by="function",
                    split_length=int(config.get("chunk_size", 800)),
                    split_overlap=int(config.get("chunk_overlap", 100)),
                    splitting_function=TokenWindowSplitter(
                        int(config.get("chunk_size", 800)),
                        int(config.get("chunk_overlap", 100)),
                    ),
                ),
            ),
        )
        pipeline.add_component("metadata", IndexMetadataComponent())
        pipeline.add_component(
            "document_embedder",
            OpenAIDocumentEmbedder(
                **_openai_component_kwargs(embedding, self._models, self._http_transport),
                meta_fields_to_embed=["title"],
                progress_bar=False,
                raise_on_failure=True,
            ),
        )
        pipeline.add_component("writer", DocumentWriter(self.document_store))
        pipeline.connect("file_router.application/pdf", "pdf_converter.sources")
        pipeline.connect(
            "file_router.application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "docx_converter.sources",
        )
        pipeline.connect("file_router.text/plain", "text_converter.sources")
        pipeline.connect("file_router.text/markdown", "markdown_converter.sources")
        for converter in (
            "pdf_converter",
            "docx_converter",
            "text_converter",
            "markdown_converter",
        ):
            pipeline.connect(f"{converter}.documents", "document_joiner.documents")
        pipeline.connect("document_joiner.documents", "splitter.documents")
        pipeline.connect("splitter.documents", "metadata.documents")
        pipeline.connect("metadata.documents", "document_embedder.documents")
        pipeline.connect("document_embedder.documents", "writer.documents")
        return pipeline

    def _build_retrieval(self) -> AsyncPipeline:
        embedding = self._models.embedding
        pipeline = AsyncPipeline()
        rewrite_generator = None
        if self._models.chat.base_url and self._models.chat.model:
            rewrite_generator = OpenAIChatGenerator(
                **_openai_component_kwargs(
                    self._models.chat, self._models, self._http_transport, max_retries=0
                )
            )
        pipeline.add_component("query_rewrite", QueryRewriteComponent(rewrite_generator))
        pipeline.add_component(
            "query_embedder",
            OpenAITextEmbedder(
                **_openai_component_kwargs(embedding, self._models, self._http_transport)
            ),
        )
        pipeline.add_component(
            "retriever", PgvectorEmbeddingRetriever(document_store=self.document_store)
        )
        pipeline.add_component("score_filter", VectorScoreFilter())
        pipeline.add_component("reranker", RerankComponent(self._reranker))
        pipeline.connect("query_rewrite.query", "query_embedder.text")
        pipeline.connect("query_rewrite.query", "reranker.query")
        pipeline.connect("query_embedder.embedding", "retriever.query_embedding")
        pipeline.connect("retriever.documents", "score_filter.documents")
        pipeline.connect("score_filter.documents", "reranker.documents")
        return pipeline

    def _build_answer(self, retrieval_service: Any) -> AsyncPipeline:
        chat = self._models.chat
        pipeline = AsyncPipeline()
        pipeline.add_component("retrieval", RetrievalComponent(retrieval_service))
        pipeline.add_component("evidence_gate", EvidenceGateComponent())
        pipeline.add_component("context", ContextComponent())
        pipeline.add_component("answer_prompt", AnswerPromptComponent())
        answer_generator = (
            OpenAIChatGenerator(
                **_openai_component_kwargs(chat, self._models, self._http_transport, max_retries=0)
            )
            if chat.base_url and chat.model
            else UnavailableChatGenerator()
        )
        pipeline.add_component("answer_generator", ConditionalChatGenerator(answer_generator))
        pipeline.add_component("citation_validator", CitationValidator())
        pipeline.connect("retrieval.result", "evidence_gate.result")
        pipeline.connect("evidence_gate.result", "context.retrieval")
        pipeline.connect("evidence_gate.sufficient", "context.sufficient")
        pipeline.connect("context.context", "answer_prompt.context")
        pipeline.connect("context.query", "answer_prompt.query")
        pipeline.connect("context.sufficient", "answer_prompt.sufficient")
        pipeline.connect("answer_prompt.prompt", "answer_generator.messages")
        pipeline.connect("answer_prompt.sufficient", "answer_generator.sufficient")
        pipeline.connect("answer_prompt.stage_timeout_seconds", "answer_generator.stage_timeout_seconds")
        pipeline.connect("answer_generator.replies", "citation_validator.replies")
        pipeline.connect("context.candidates", "citation_validator.candidates")
        return pipeline
