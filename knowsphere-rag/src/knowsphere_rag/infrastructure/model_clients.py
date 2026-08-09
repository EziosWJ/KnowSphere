"""外部模型服务的可替换异步 HTTP 适配器。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings


class ModelClientError(RuntimeError):
    """不包含上游请求正文或密钥的模型调用错误。"""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage


@dataclass(frozen=True)
class RerankResult:
    index: int
    score: float


class _BaseModelClient:
    def __init__(
        self,
        *,
        stage: str,
        settings: ModelEndpointSettings,
        model_settings: ModelSettings,
        client: httpx.AsyncClient,
        retry_delay_seconds: float = 0.1,
    ) -> None:
        if not settings.base_url:
            raise ValueError(f"{stage} 模型未配置 base_url")
        self._stage = stage
        self._settings = settings
        self._timeout_seconds = model_settings.timeout_seconds
        self._client = client
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)
        self._retry_delay_seconds = retry_delay_seconds

    def _url(self, path: str) -> str:
        return f"{self._settings.base_url.rstrip('/')}{path}"

    def _headers(self) -> dict[str, str]:
        if not self._settings.api_key:
            return {}
        return {"Authorization": f"Bearer {self._settings.api_key}"}

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(self._settings.max_retries + 1):
            try:
                async with self._semaphore:
                    response = await self._client.request(
                        method,
                        self._url(path),
                        headers=self._headers(),
                        timeout=self._timeout_seconds,
                        **kwargs,
                    )
                if response.status_code < 400:
                    return response
                if not _retryable_status(response.status_code):
                    raise ModelClientError(self._stage, f"模型服务返回 HTTP {response.status_code}")
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt == self._settings.max_retries:
                    raise ModelClientError(self._stage, "模型服务请求超时或网络不可用") from exc
            if attempt == self._settings.max_retries:
                raise ModelClientError(self._stage, "模型服务暂时不可用")
            await asyncio.sleep(self._retry_delay_seconds * (attempt + 1))
        raise AssertionError("unreachable")


class EmbeddingClient(_BaseModelClient):
    def __init__(
        self,
        settings: ModelEndpointSettings,
        model_settings: ModelSettings,
        client: httpx.AsyncClient,
        *,
        retry_delay_seconds: float = 0.1,
    ) -> None:
        super().__init__(
            stage="embedding",
            settings=settings,
            model_settings=model_settings,
            client=client,
            retry_delay_seconds=retry_delay_seconds,
        )

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self._settings.model:
            raise ModelClientError("embedding", "Embedding 模型未配置")
        response = await self._request(
            "POST",
            "/v1/embeddings",
            json={"model": self._settings.model, "input": list(texts)},
        )
        try:
            entries = response.json()["data"]
            ordered = sorted(entries, key=lambda entry: entry["index"])
            return [list(entry["embedding"]) for entry in ordered]
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelClientError("embedding", "Embedding 服务响应格式无效") from exc


class RerankerClient(_BaseModelClient):
    def __init__(
        self,
        settings: ModelEndpointSettings,
        model_settings: ModelSettings,
        client: httpx.AsyncClient,
        *,
        retry_delay_seconds: float = 0.1,
    ) -> None:
        super().__init__(
            stage="rerank",
            settings=settings,
            model_settings=model_settings,
            client=client,
            retry_delay_seconds=retry_delay_seconds,
        )

    async def rerank(self, query: str, documents: Sequence[str]) -> list[RerankResult]:
        if not documents:
            return []
        payload: dict[str, Any] = {"query": query, "documents": list(documents)}
        if self._settings.model:
            payload["model"] = self._settings.model
        response = await self._request("POST", "/rerank", json=payload)
        try:
            return [
                RerankResult(index=int(item["index"]), score=float(item["relevance_score"]))
                for item in response.json()["results"]
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelClientError("rerank", "Reranker 服务响应格式无效") from exc


class ChatClient(_BaseModelClient):
    def __init__(
        self,
        settings: ModelEndpointSettings,
        model_settings: ModelSettings,
        client: httpx.AsyncClient,
        *,
        retry_delay_seconds: float = 0.1,
    ) -> None:
        super().__init__(
            stage="chat",
            settings=settings,
            model_settings=model_settings,
            client=client,
            retry_delay_seconds=retry_delay_seconds,
        )

    async def complete(self, messages: Sequence[dict[str, str]]) -> tuple[str, dict[str, Any]]:
        response = await self._request("POST", "/v1/chat/completions", json=self._payload(messages))
        try:
            payload = response.json()
            return str(payload["choices"][0]["message"]["content"]), dict(payload.get("usage", {}))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ModelClientError("chat", "Chat 服务响应格式无效") from exc

    async def stream(self, messages: Sequence[dict[str, str]]) -> AsyncIterator[str]:
        payload = self._payload(messages)
        payload["stream"] = True
        try:
            async with self._semaphore:
                async with self._client.stream(
                    "POST",
                    self._url("/v1/chat/completions"),
                    headers=self._headers(),
                    json=payload,
                    timeout=self._timeout_seconds,
                ) as response:
                    if response.status_code >= 400:
                        raise ModelClientError("chat", f"模型服务返回 HTTP {response.status_code}")
                    async for line in response.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        raw_payload = line.removeprefix("data: ")
                        if raw_payload == "[DONE]":
                            return
                        try:
                            token = json.loads(raw_payload)["choices"][0]["delta"].get("content")
                        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
                            raise ModelClientError("chat", "Chat 流式响应格式无效") from exc
                        if token:
                            yield str(token)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ModelClientError("chat", "Chat 流式请求超时或网络不可用") from exc

    def _payload(self, messages: Sequence[dict[str, str]]) -> dict[str, Any]:
        if not self._settings.model:
            raise ModelClientError("chat", "Chat 模型未配置")
        return {"model": self._settings.model, "messages": list(messages)}


def _retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code <= 599
