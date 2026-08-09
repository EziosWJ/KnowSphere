"""未配置真实模型时使用的显式失败端口。"""

from __future__ import annotations

import httpx

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings
from knowsphere_rag.infrastructure.model_clients import ChatClient, EmbeddingClient, ModelClientError, RerankResult, RerankerClient


class UnavailableEmbedding:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise ModelClientError("embedding", "Embedding 模型未配置")


class UnavailableChat:
    async def complete(self, messages: list[dict[str, str]]) -> tuple[str, dict]:
        raise ModelClientError("chat", "Chat 模型未配置")

    async def stream(self, messages: list[dict[str, str]]):
        raise ModelClientError("chat", "Chat 模型未配置")
        yield ""


class ConfiguredChat:
    def __init__(self, endpoint: ModelEndpointSettings, settings: ModelSettings) -> None:
        self._endpoint = endpoint
        self._settings = settings

    async def complete(self, messages: list[dict[str, str]]) -> tuple[str, dict]:
        async with httpx.AsyncClient() as client:
            return await ChatClient(self._endpoint, self._settings, client).complete(messages)

    async def stream(self, messages: list[dict[str, str]]):
        async with httpx.AsyncClient() as client:
            async for token in ChatClient(self._endpoint, self._settings, client).stream(messages):
                yield token


class ConfiguredEmbedding:
    def __init__(self, endpoint: ModelEndpointSettings, settings: ModelSettings) -> None:
        self._endpoint = endpoint
        self._settings = settings

    async def embed(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient() as client:
            return await EmbeddingClient(self._endpoint, self._settings, client).embed(texts)


class ConfiguredReranker:
    def __init__(self, endpoint: ModelEndpointSettings, settings: ModelSettings) -> None:
        self._endpoint = endpoint
        self._settings = settings

    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        async with httpx.AsyncClient() as client:
            return await RerankerClient(self._endpoint, self._settings, client).rerank(query, documents)


class ConfiguredQueryRewriter:
    def __init__(self, endpoint: ModelEndpointSettings, settings: ModelSettings) -> None:
        self._endpoint = endpoint
        self._settings = settings

    async def rewrite(self, query: str) -> str:
        async with httpx.AsyncClient() as client:
            rewritten, _ = await ChatClient(self._endpoint, self._settings, client).complete([
                {"role": "system", "content": "将问题改写为简洁的知识库检索查询；只输出改写后的查询。"},
                {"role": "user", "content": query},
            ])
        return rewritten
