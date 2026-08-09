from __future__ import annotations

import json

import httpx
import pytest

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings
from knowsphere_rag.infrastructure.model_clients import (
    ChatClient,
    EmbeddingClient,
    ModelClientError,
    RerankerClient,
)


def _settings(**kwargs: object) -> ModelEndpointSettings:
    return ModelEndpointSettings(base_url="https://models.example", model="test-model", **kwargs)


@pytest.mark.asyncio
async def test_embedding_uses_openai_compatible_endpoint_and_orders_response() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {"model": "test-model", "input": ["first", "second"]}
        return httpx.Response(
            200,
            json={"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = EmbeddingClient(_settings(api_key="test-key"), ModelSettings(), http_client)
        assert await client.embed(["first", "second"]) == [[1.0], [2.0]]


@pytest.mark.asyncio
async def test_embedding_retries_transient_failure() -> None:
    attempts = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = EmbeddingClient(_settings(), ModelSettings(), http_client, retry_delay_seconds=0)
        assert await client.embed(["retry"]) == [[1.0]]
    assert attempts == 2


@pytest.mark.asyncio
async def test_reranker_returns_indices_and_scores() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rerank"
        return httpx.Response(
            200,
            json={"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = RerankerClient(_settings(), ModelSettings(), http_client)
        results = await client.rerank("question", ["first", "second"])
    assert [(item.index, item.score) for item in results] == [(1, 0.9), (0, 0.2)]


@pytest.mark.asyncio
async def test_chat_complete_and_stream_parse_openai_payloads() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("stream"):
            return httpx.Response(
                200,
                content=(
                    'data: {"choices":[{"delta":{"content":"你"}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
                    "data: [DONE]\n\n"
                ),
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "完整回答"}}], "usage": {"total_tokens": 3}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = ChatClient(_settings(), ModelSettings(), http_client)
        answer, usage = await client.complete([{"role": "user", "content": "问题"}])
        tokens = [
            token
            async for token in client.stream([{"role": "user", "content": "问题"}])
        ]
    assert answer == "完整回答"
    assert usage == {"total_tokens": 3}
    assert tokens == ["你", "好"]


@pytest.mark.asyncio
async def test_model_client_error_hides_upstream_response_body() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="sensitive upstream body")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = EmbeddingClient(_settings(), ModelSettings(), http_client)
        with pytest.raises(ModelClientError, match="HTTP 400") as error:
            await client.embed(["question"])
    assert "sensitive" not in str(error.value)
