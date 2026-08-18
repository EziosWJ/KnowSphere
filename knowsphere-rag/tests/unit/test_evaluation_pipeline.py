from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

from haystack import Document
from haystack.dataclasses import ChatMessage
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage

from knowsphere_rag.application.chat import ChatService
from knowsphere_rag.application.evaluation import EvaluationSample, report
from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.bootstrap.config import (
    DatabaseSettings,
    ModelEndpointSettings,
    ModelSettings,
)
from knowsphere_rag.domain.retrieval import ActiveKnowledgeBaseIndex
from knowsphere_rag.infrastructure.haystack_document_store import create_haystack_document_store
from knowsphere_rag.infrastructure.model_clients import RerankResult
from knowsphere_rag.pipelines.factory import HaystackPipelineFactory


FIXTURES = Path(__file__).parents[1] / "fixtures"
PROFILE_ID = "profile_evaluation"
PROFILE_VERSION = 1


def _semantic_vector(text: str) -> list[float]:
    lowered = text.lower()
    values = [
        float("材料" in text or "证明" in text),
        float(any(word in text for word in ("进度", "状态", "受理编号"))),
        float("退役" in text),
        float(any(word in text for word in ("房地产", "不动产", "房产", "登记"))),
    ] + [0.0] * 1020
    if not any(values):
        values[4] = float(bool(lowered.strip()))
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values]


def _embedding_response(texts: list[str]) -> CreateEmbeddingResponse:
    return CreateEmbeddingResponse(
        data=[
            Embedding(embedding=_semantic_vector(text), index=index, object="embedding")
            for index, text in enumerate(texts)
        ],
        model="mock-multilingual-embedding",
        object="list",
        usage=Usage(prompt_tokens=len(texts), total_tokens=len(texts)),
    )


async def _embed(*, input: str | list[str], **kwargs: Any) -> CreateEmbeddingResponse:
    texts = [input] if isinstance(input, str) else input
    return _embedding_response(texts)


class _Reranker:
    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        query_vector = _semantic_vector(query)
        return [
            RerankResult(
                index=index,
                score=sum(
                    left * right
                    for left, right in zip(query_vector, _semantic_vector(document), strict=True)
                ),
            )
            for index, document in enumerate(documents)
        ]


class _Repository:
    def __init__(self, indexes: dict[str, ActiveKnowledgeBaseIndex]) -> None:
        self._indexes = indexes

    async def active_indexes(self, knowledge_base_ids: list[str]) -> list[ActiveKnowledgeBaseIndex]:
        return [self._indexes[knowledge_base_id] for knowledge_base_id in knowledge_base_ids]


class _Generator:
    def __init__(self) -> None:
        self.calls = 0

    async def run_async(self, messages: list[ChatMessage], streaming_callback=None):
        self.calls += 1
        assert "[c1]" in messages[0].text
        return {"replies": [ChatMessage.from_assistant("依据资料回答。[c1]")]}


def _filter_values(filters: dict[str, Any], field: str) -> set[str]:
    values: set[str] = set()
    if filters.get("field") == field:
        value = filters.get("value")
        if isinstance(value, list):
            values.update(str(item) for item in value)
        else:
            values.add(str(value))
    for condition in filters.get("conditions", []):
        values.update(_filter_values(condition, field))
    return values


async def test_two_industries_run_through_the_same_complete_haystack_pipelines() -> None:
    manifest = json.loads((FIXTURES / "evaluation_cases.json").read_text(encoding="utf-8"))
    models = ModelSettings(
        embedding=ModelEndpointSettings(
            base_url="http://mock-embedding", model="mock-multilingual-embedding"
        ),
        chat=ModelEndpointSettings(base_url="http://mock-chat", model="mock-chat"),
    )
    factory = HaystackPipelineFactory(
        create_haystack_document_store(DatabaseSettings()), models, reranker=_Reranker()
    )
    stored: list[Document] = []

    async def write_documents_async(*, documents: list[Document], policy: Any) -> int:
        stored.extend(documents)
        return len(documents)

    factory.document_store.write_documents_async = write_documents_async
    indexing = factory.indexing_pipeline(
        PROFILE_ID, PROFILE_VERSION, {"chunk_size": 300, "chunk_overlap": 30}
    )
    indexing.get_component("document_embedder").async_client.embeddings.create = AsyncMock(
        side_effect=_embed
    )

    active_keys: dict[str, list[str]] = {}
    expected_ids: dict[tuple[str, str], str] = {}
    for industry_case in manifest["cases"]:
        knowledge_base_id = f"kb_{industry_case['industry']}"
        active_keys[knowledge_base_id] = []
        for document_case in industry_case["documents"]:
            path = FIXTURES / document_case["path"]
            document_id = f"doc_{industry_case['industry']}_{path.stem}"
            expected_ids[(knowledge_base_id, path.name)] = document_id
            active_keys[knowledge_base_id].append(f"{document_id}:1")
            await indexing.run_async(
                data={
                    "file_router": {"sources": [path]},
                    "metadata": {
                        "knowledge_base_id": knowledge_base_id,
                        "knowledge_base_index_version": 1,
                        "document_id": document_id,
                        "document_index_version": 1,
                        "source_filename": path.name,
                        "metadata": document_case["metadata"],
                    },
                }
            )

    retrieval_pipeline = factory.retrieval_pipeline(PROFILE_ID, PROFILE_VERSION)
    retrieval_pipeline.get_component(
        "query_embedder"
    ).async_client.embeddings.create = AsyncMock(side_effect=_embed)

    async def retrieve_documents(**kwargs: Any) -> list[Document]:
        allowed_kbs = _filter_values(kwargs["filters"], "meta.knowledge_base_id")
        allowed_versions = _filter_values(kwargs["filters"], "meta.document_version_key")
        query_embedding = kwargs["query_embedding"]
        matches = []
        for document in stored:
            if document.meta["knowledge_base_id"] not in allowed_kbs:
                continue
            if document.meta["document_version_key"] not in allowed_versions:
                continue
            score = sum(
                left * right
                for left, right in zip(query_embedding, document.embedding or [], strict=True)
            )
            matches.append(replace(document, score=score))
        return sorted(matches, key=lambda document: document.score or 0.0, reverse=True)[
            : kwargs["top_k"]
        ]

    factory.document_store._embedding_retrieval_async = retrieve_documents
    indexes = {
        knowledge_base_id: ActiveKnowledgeBaseIndex(
            knowledge_base_id=knowledge_base_id,
            index_version=1,
            embedding_model_alias="mock-multilingual-embedding",
            embedding_dimension=1024,
            rag_profile_id=PROFILE_ID,
            rag_profile_version=PROFILE_VERSION,
            retrieval_config={
                "top_k": 5,
                "min_vector_score": 0.5,
                "reranker_enabled": True,
                "reranker_required": True,
                "rerank_top_k": 3,
            },
            generation_config={"context_max_tokens": 6000},
            active_document_version_keys=tuple(keys),
        )
        for knowledge_base_id, keys in active_keys.items()
    }
    retrieval = RetrievalService(_Repository(indexes), factory)
    chat = ChatService(retrieval, factory, insufficient_answer="资料不足")
    generator = _Generator()
    factory.answer_pipeline(retrieval).get_component("answer_generator")._generator = generator

    samples: list[EvaluationSample] = []
    for industry_case in manifest["cases"]:
        knowledge_base_id = f"kb_{industry_case['industry']}"
        for question in industry_case["questions"]:
            retrieval_result = await retrieval.retrieve(
                request_id=f"req_{question['id']}",
                query=question["query"],
                knowledge_base_ids=[knowledge_base_id],
                metadata_filter={},
                debug=True,
            )
            chat_result = await chat.answer(
                request_id=f"req_chat_{question['id']}",
                query=question["query"],
                knowledge_base_ids=[knowledge_base_id],
                metadata_filter={},
                debug=False,
            )
            expected_id = (
                expected_ids[(knowledge_base_id, question["expected_document"])]
                if question["expected_document"]
                else None
            )
            candidate_ids = [candidate.document_id for candidate in retrieval_result.candidates]
            samples.append(
                EvaluationSample(
                    expected_document_id=expected_id,
                    retrieved_document_ids=candidate_ids,
                    reranked_document_ids=candidate_ids,
                    citation_document_ids=[
                        citation.document_id for citation in chat_result.citations
                    ],
                    expected_insufficient=question["expect_insufficient"],
                    actual_insufficient=chat_result.status == "insufficient",
                    timings_ms=(retrieval_result.debug or {})["timings_ms"],
                )
            )

    result = report(samples)
    assert result.recall_at_k == 1.0
    assert result.rerank_recall_at_k == 1.0
    assert result.citation_precision == 1.0
    assert result.insufficient_accuracy == 1.0
    assert generator.calls == 2
    assert factory.indexing_pipeline(PROFILE_ID, PROFILE_VERSION, {}) is indexing
    assert factory.retrieval_pipeline(PROFILE_ID, PROFILE_VERSION) is retrieval_pipeline
