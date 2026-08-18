"""本地 Reranker 的运行时适配器。"""

from __future__ import annotations

import httpx

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings
from knowsphere_rag.infrastructure.model_clients import RerankResult, RerankerClient


class ConfiguredReranker:
    def __init__(self, endpoint: ModelEndpointSettings, settings: ModelSettings) -> None:
        self._endpoint = endpoint
        self._settings = settings

    async def rerank(self, query: str, documents: list[str]) -> list[RerankResult]:
        async with httpx.AsyncClient() as client:
            return await RerankerClient(self._endpoint, self._settings, client).rerank(query, documents)
