"""RAG 执行能力状态。

能力状态和基础 `/ready` 明确分离：管理基础只依赖数据库、迁移、Schema
和内部鉴权；索引、问答、Worker、Reranker 的状态分别表达其真实可执行性。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, Settings
from knowsphere_rag.infrastructure.readiness import ReadinessChecker
from knowsphere_rag.infrastructure.worker_heartbeat import PostgresWorkerHeartbeat


class ReadinessProbe(Protocol):
    async def check(self) -> tuple[bool, dict[str, dict[str, Any]]]: ...


class WorkerHeartbeatProbe(Protocol):
    async def check(self) -> dict[str, Any]: ...


HealthProbe = Callable[[str, ModelEndpointSettings], Awaitable[bool]]

_MODEL_FIELDS = ("base_url", "model", "api_key", "health_url")


class CapabilityChecker:
    """组合基础就绪、模型健康和 Worker 心跳为安全能力视图。"""

    def __init__(
        self,
        settings: Settings,
        *,
        readiness_checker: ReadinessProbe | None = None,
        worker_heartbeat: WorkerHeartbeatProbe | None = None,
        health_probe: HealthProbe | None = None,
    ) -> None:
        self._settings = settings
        self._readiness = readiness_checker or ReadinessChecker(settings)
        self._worker = worker_heartbeat or PostgresWorkerHeartbeat(
            settings.database,
            worker_name=settings.indexing.worker_name,
            timeout_seconds=settings.indexing.worker_heartbeat_timeout_seconds,
        )
        self._health_probe = health_probe or (
            lambda name, endpoint: _probe_model_health(
                name, endpoint, timeout_seconds=settings.models.health_timeout_seconds
            )
        )

    async def check(self) -> dict[str, dict[str, Any]]:
        foundation_ready, _ = await self._readiness.check()
        embedding, chat, reranker = await asyncio.gather(
            self._model_status("embedding", self._settings.models.embedding, required=True),
            self._model_status("chat", self._settings.models.chat, required=True),
            self._model_status("reranker", self._settings.models.reranker, required=False),
        )
        worker = await self._worker.check()

        return {
            "knowledge_management": _foundation_status(foundation_ready),
            "indexing": _indexing_status(foundation_ready, embedding, worker),
            "question_answering": _question_answering_status(
                foundation_ready, embedding, chat, reranker
            ),
            "worker": _normalize_worker_status(worker),
            "reranker": reranker,
        }

    async def _model_status(
        self,
        name: str,
        endpoint: ModelEndpointSettings,
        *,
        required: bool,
    ) -> dict[str, Any]:
        missing = [
            field
            for field in _MODEL_FIELDS
            if _missing_endpoint_value(getattr(endpoint, field))
        ]
        if missing:
            return _model_unavailable(
                f"{name.upper()}_NOT_CONFIGURED",
                missing=missing,
                optional=not required,
            )
        try:
            healthy = await self._health_probe(name, endpoint)
        except Exception:
            healthy = False
        if healthy:
            return {"status": "available", "reason": "MODEL_HEALTHY"}
        if required:
            return _model_unavailable("MODEL_HEALTHCHECK_FAILED")
        return {
            "status": "degraded",
            "reason": "MODEL_HEALTHCHECK_FAILED",
            "optional": True,
        }


async def _probe_model_health(
    name: str,
    endpoint: ModelEndpointSettings,
    *,
    timeout_seconds: float,
) -> bool:
    del name  # 仅用于统一的可替换探针签名；不写入响应，避免暴露地址。
    assert endpoint.health_url is not None
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.get(endpoint.health_url)
            response.raise_for_status()
    except httpx.HTTPError:
        return False
    return True


def _foundation_status(ready: bool) -> dict[str, Any]:
    if ready:
        return {"status": "available", "reason": "FOUNDATION_READY"}
    return {"status": "unavailable", "reason": "FOUNDATION_NOT_READY"}


def _indexing_status(
    foundation_ready: bool,
    embedding: dict[str, Any],
    worker: dict[str, Any],
) -> dict[str, Any]:
    if not foundation_ready:
        return {"status": "unavailable", "reason": "FOUNDATION_NOT_READY"}
    if embedding.get("status") != "available":
        return {"status": "unavailable", "reason": "EMBEDDING_NOT_AVAILABLE"}
    if worker.get("status") != "available":
        return {"status": "unavailable", "reason": "WORKER_NOT_AVAILABLE"}
    return {"status": "available", "reason": "READY"}


def _question_answering_status(
    foundation_ready: bool,
    embedding: dict[str, Any],
    chat: dict[str, Any],
    reranker: dict[str, Any],
) -> dict[str, Any]:
    if not foundation_ready:
        return {"status": "unavailable", "reason": "FOUNDATION_NOT_READY"}
    if embedding.get("status") != "available":
        return {"status": "unavailable", "reason": "EMBEDDING_NOT_AVAILABLE"}
    if chat.get("status") != "available":
        return {"status": "unavailable", "reason": "CHAT_NOT_AVAILABLE"}
    if reranker.get("status") == "degraded":
        return {"status": "degraded", "reason": "RERANKER_DEGRADED"}
    # Reranker 未配置是可选能力缺失，向量排序仍可提供问答，不降低管理基础。
    return {"status": "available", "reason": "READY"}


def _normalize_worker_status(worker: dict[str, Any]) -> dict[str, Any]:
    status = worker.get("status")
    if status not in {"available", "unavailable", "degraded"}:
        return {"status": "unavailable", "reason": "WORKER_HEARTBEAT_UNAVAILABLE"}
    return {
        "status": status,
        "reason": worker.get("reason", "WORKER_HEARTBEAT_UNAVAILABLE"),
    }


def _model_unavailable(
    code: str,
    *,
    missing: list[str] | None = None,
    optional: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {"status": "unavailable", "reason": code}
    if missing:
        result["missing"] = missing
    if optional:
        result["optional"] = True
    return result


def _missing_endpoint_value(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())
