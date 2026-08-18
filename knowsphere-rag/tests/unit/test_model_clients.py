from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest
from haystack import Document
from haystack.dataclasses import ChatMessage, StreamingChunk

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings
from knowsphere_rag.infrastructure.model_clients import (
    ModelClientError,
    RerankerClient,
)
from knowsphere_rag.pipelines.factory import _openai_component_kwargs
from haystack.components.embedders import OpenAIDocumentEmbedder, OpenAITextEmbedder
from haystack.components.generators.chat import OpenAIChatGenerator
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage
from openai.types.chat import ChatCompletion, ChatCompletionChunk


def _settings(**kwargs: object) -> ModelEndpointSettings:
    return ModelEndpointSettings(base_url="https://models.example", model="test-model", **kwargs)


async def test_official_text_and_document_embedders_use_openai_contract_and_title() -> None:
    kwargs = _openai_component_kwargs(_settings(api_key="test-key"), ModelSettings())
    response = CreateEmbeddingResponse(
        data=[Embedding(embedding=[0.0, 1.0], index=0, object="embedding")],
        model="test-model",
        object="list",
        usage=Usage(prompt_tokens=1, total_tokens=1),
    )
    text_embedder = OpenAITextEmbedder(**kwargs)
    text_embedder.async_client.embeddings.create = AsyncMock(return_value=response)
    document_embedder = OpenAIDocumentEmbedder(
        **kwargs, meta_fields_to_embed=["title"], progress_bar=False, raise_on_failure=True
    )
    document_embedder.async_client.embeddings.create = AsyncMock(return_value=response)

    text = await text_embedder.run_async(text="question")
    documents = await document_embedder.run_async(
        documents=[Document(content="content", meta={"title": "Guide"})]
    )

    assert text["embedding"] == [0.0, 1.0]
    assert documents["documents"][0].embedding == [0.0, 1.0]
    assert text_embedder.api_base_url == "https://models.example/v1"
    assert document_embedder.async_client.embeddings.create.await_args.kwargs["input"] == [
        "Guide\ncontent"
    ]


async def test_official_chat_generator_maps_response_and_stream_tokens() -> None:
    generator = OpenAIChatGenerator(**_openai_component_kwargs(_settings(), ModelSettings()))
    completion = ChatCompletion.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "test-model",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "完整回答"}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
    )
    generator.async_client.chat.completions.create = AsyncMock(return_value=completion)
    complete = await generator.run_async(messages=[ChatMessage.from_user("问题")])
    tokens: list[str] = []

    async def callback(chunk: StreamingChunk) -> None:
        tokens.append(chunk.content)

    class _Chunks:
        def __init__(self) -> None:
            self._chunks = iter(
                [
                    ChatCompletionChunk.model_validate(
                        {
                            "id": "x", "object": "chat.completion.chunk", "created": 0,
                            "model": "test-model", "choices": [
                                {"index": 0, "delta": {"content": "你"}, "finish_reason": None}
                            ],
                        }
                    ),
                    ChatCompletionChunk.model_validate(
                        {
                            "id": "x", "object": "chat.completion.chunk", "created": 0,
                            "model": "test-model", "choices": [
                                {"index": 0, "delta": {"content": "好"}, "finish_reason": "stop"}
                            ],
                        }
                    ),
                ]
            )

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self._chunks)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

    generator.async_client.chat.completions.create = AsyncMock(return_value=_Chunks())
    streamed = await generator.run_async(
        messages=[ChatMessage.from_user("问题")], streaming_callback=callback
    )
    assert complete["replies"][0].text == "完整回答"
    assert streamed["replies"][0].text == "你好"
    assert tokens == ["你", "好"]


async def test_reranker_returns_indices_and_scores() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rerank"
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = RerankerClient(_settings(), ModelSettings(), http_client)
        results = await client.rerank("question", ["first", "second"])
    assert [(item.index, item.score) for item in results] == [(1, 0.9), (0, 0.2)]


async def test_reranker_does_not_duplicate_v1_in_configured_base_url() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rerank"
        return httpx.Response(200, json={"results": []})

    endpoint = ModelEndpointSettings(base_url="http://reranker/v1", model="reranker")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = RerankerClient(endpoint, ModelSettings(), http_client)
        assert await client.rerank("question", ["document"]) == []


async def test_reranker_error_hides_upstream_response_body() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="sensitive upstream body")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = RerankerClient(_settings(), ModelSettings(), http_client)
        with pytest.raises(ModelClientError, match="HTTP 400") as error:
            await client.rerank("question", ["document"])
    assert "sensitive" not in str(error.value)
