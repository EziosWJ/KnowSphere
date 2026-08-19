from __future__ import annotations

from typing import Any

from knowsphere_rag.application.capabilities import CapabilityChecker
from knowsphere_rag.bootstrap.config import (
    ModelEndpointSettings,
    SecuritySettings,
    Settings,
)
from knowsphere_rag.infrastructure.readiness import ReadinessChecker


REQUIRED_OBJECTS = {
    "rag.rag_profile",
    "rag.knowledge_base",
    "rag.document",
    "rag.document_index_version",
    "rag.index_job",
    "rag.knowledge_base_index_version",
    "rag.retrieval_trace",
    "rag.haystack_documents",
    "rag.worker_heartbeat",
    "rag.ix_index_job_pending",
    "rag.ix_index_job_claimable",
    "rag.ix_haystack_documents_keyword",
    "rag.ix_haystack_documents_embedding_hnsw",
}


class _Database:
    def __init__(
        self,
        *,
        migration: str = "20260818_0012",
        objects: set[str] | None = None,
        invalid_indexes: set[str] | None = None,
    ) -> None:
        self.migration = migration
        self.objects = REQUIRED_OBJECTS if objects is None else objects
        self.invalid_indexes = invalid_indexes or set()

    async def fetchval(self, query: str, *args: Any) -> Any:
        if "pg_extension" in query:
            return "0.8.1"
        if "alembic_version" in query:
            return self.migration
        if "pg_index" in query:
            object_name = f"{args[0]}.{args[1]}"
            return object_name in self.objects and object_name not in self.invalid_indexes
        if "pg_class relation" in query:
            return f"{args[0]}.{args[1]}" in self.objects
        raise AssertionError(f"unexpected fetchval query: {query}")

    async def fetch(self, query: str, *args: Any) -> list[dict[str, str]]:
        if "alembic_version" in query:
            return [{"version_num": self.migration}]
        raise AssertionError(f"unexpected fetch query: {query}")

    async def close(self) -> None:
        return None


async def test_ready_checks_migration_schema_and_internal_key_without_model_health() -> None:
    database = _Database()
    connection_options: dict[str, Any] = {}

    async def connect(_: str, **options: Any) -> _Database:
        connection_options.update(options)
        return database

    checker = ReadinessChecker(
        Settings(security=SecuritySettings(internal_api_key="internal-only")),
        connection_factory=connect,
    )

    ready, checks = await checker.check()

    assert ready is True
    assert checks["database"]["status"] == "ok"
    assert checks["pgvector"]["status"] == "ok"
    assert checks["migrations"]["status"] == "ok"
    assert checks["schema"]["status"] == "ok"
    assert checks["internal_api_key"]["status"] == "ok"
    assert connection_options["command_timeout"] == 5


async def test_ready_is_not_ready_with_safe_reasons_when_migration_or_schema_is_missing() -> None:
    database = _Database(
        migration="20260803_0006",
        objects=REQUIRED_OBJECTS - {"rag.haystack_documents", "rag.ix_index_job_pending"},
    )

    async def connect(_: str, **__: Any) -> _Database:
        return database

    checker = ReadinessChecker(
        Settings(security=SecuritySettings(internal_api_key="internal-only")),
        connection_factory=connect,
    )

    ready, checks = await checker.check()

    assert ready is False
    assert checks["migrations"]["status"] == "failed"
    assert checks["migrations"]["code"] == "MIGRATION_NOT_AT_HEAD"
    assert checks["schema"]["status"] == "failed"
    assert checks["schema"]["code"] == "SCHEMA_OBJECT_MISSING"
    assert "internal-only" not in repr(checks)


async def test_missing_internal_key_does_not_leak_database_or_model_details() -> None:
    database = _Database()

    async def connect(_: str, **__: Any) -> _Database:
        return database

    checker = ReadinessChecker(Settings(), connection_factory=connect)

    ready, checks = await checker.check()

    assert ready is False
    assert checks["internal_api_key"]["code"] == "INTERNAL_API_KEY_NOT_CONFIGURED"
    assert "postgresql://" not in repr(checks)


async def test_database_failure_returns_non_ready_safe_reason() -> None:
    async def connect(_: str, **__: Any) -> _Database:
        raise OSError("postgresql://user:password@db.internal/rag connection refused")

    checker = ReadinessChecker(
        Settings(security=SecuritySettings(internal_api_key="internal-only")),
        connection_factory=connect,
    )

    ready, checks = await checker.check()

    assert ready is False
    assert checks["database"]["code"] == "DATABASE_UNAVAILABLE"
    assert "password" not in repr(checks)
    assert "db.internal" not in repr(checks)


async def test_ready_rejects_an_invalid_required_index() -> None:
    database = _Database(invalid_indexes={"rag.ix_index_job_pending"})

    async def connect(_: str, **__: Any) -> _Database:
        return database

    checker = ReadinessChecker(
        Settings(security=SecuritySettings(internal_api_key="internal-only")),
        connection_factory=connect,
    )

    ready, checks = await checker.check()

    assert ready is False
    assert checks["schema"]["code"] == "SCHEMA_OBJECT_MISSING"
    assert "rag.ix_index_job_pending" in checks["schema"]["missing"]


class _Ready:
    async def check(self) -> tuple[bool, dict[str, dict[str, str]]]:
        return True, {
            "database": {"status": "ok"},
            "pgvector": {"status": "ok"},
            "migrations": {"status": "ok"},
            "schema": {"status": "ok"},
            "internal_api_key": {"status": "ok"},
        }


class _Heartbeat:
    def __init__(self, result: dict[str, str]) -> None:
        self.result = result

    async def check(self) -> dict[str, str]:
        return self.result


async def test_capabilities_keep_management_available_when_optional_reranker_is_unconfigured(
) -> None:
    settings = Settings(
        security=SecuritySettings(internal_api_key="internal-only"),
        models={
            "embedding": ModelEndpointSettings(
                base_url="http://embedding.internal",
                model="embedding-model",
                api_key="embedding-secret",
                health_url="http://embedding.internal/health",
            ),
            "chat": ModelEndpointSettings(
                base_url="http://chat.internal",
                model="chat-model",
                api_key="chat-secret",
                health_url="http://chat.internal/health",
            ),
        },
    )

    async def probe(_: str, __: ModelEndpointSettings) -> bool:
        return True

    checker = CapabilityChecker(
        settings,
        readiness_checker=_Ready(),
        worker_heartbeat=_Heartbeat({"status": "available", "reason": "HEARTBEAT_FRESH"}),
        health_probe=probe,
    )

    report = await checker.check()

    assert report["knowledge_management"]["status"] == "available"
    assert report["indexing"]["status"] == "available"
    assert report["question_answering"]["status"] == "available"
    assert report["worker"]["status"] == "available"
    assert report["reranker"]["status"] == "unavailable"
    assert report["reranker"]["reason"] == "RERANKER_NOT_CONFIGURED"


async def test_capabilities_require_complete_model_configuration_and_mark_stale_worker() -> None:
    settings = Settings(
        security=SecuritySettings(internal_api_key="internal-only"),
        models={
            "embedding": ModelEndpointSettings(
                base_url="http://embedding.internal",
                model="embedding-model",
                api_key=None,
                health_url="http://embedding.internal/health",
            ),
            "chat": ModelEndpointSettings(),
            "reranker": ModelEndpointSettings(
                base_url="http://reranker.internal",
                model="reranker-model",
                api_key="reranker-secret",
                health_url="http://reranker.internal/health",
            ),
        },
    )

    async def probe(_: str, __: ModelEndpointSettings) -> bool:
        return False

    checker = CapabilityChecker(
        settings,
        readiness_checker=_Ready(),
        worker_heartbeat=_Heartbeat({"status": "unavailable", "reason": "HEARTBEAT_EXPIRED"}),
        health_probe=probe,
    )

    report = await checker.check()

    assert report["indexing"]["status"] == "unavailable"
    assert report["question_answering"]["status"] == "unavailable"
    assert report["reranker"]["status"] == "degraded"
    assert report["worker"]["reason"] == "HEARTBEAT_EXPIRED"
    assert report["knowledge_management"]["status"] == "available"


async def test_configured_unhealthy_optional_reranker_is_degraded_without_blocking_management(
) -> None:
    settings = Settings(
        security=SecuritySettings(internal_api_key="internal-only"),
        models={
            "embedding": ModelEndpointSettings(
                base_url="http://embedding.internal",
                model="embedding-model",
                api_key="embedding-secret",
                health_url="http://embedding.internal/health",
            ),
            "chat": ModelEndpointSettings(
                base_url="http://chat.internal",
                model="chat-model",
                api_key="chat-secret",
                health_url="http://chat.internal/health",
            ),
            "reranker": ModelEndpointSettings(
                base_url="http://reranker.internal",
                model="reranker-model",
                api_key="reranker-secret",
                health_url="http://reranker.internal/health",
            ),
        },
    )

    async def probe(name: str, _: ModelEndpointSettings) -> bool:
        return name != "reranker"

    checker = CapabilityChecker(
        settings,
        readiness_checker=_Ready(),
        worker_heartbeat=_Heartbeat({"status": "available", "reason": "HEARTBEAT_FRESH"}),
        health_probe=probe,
    )

    report = await checker.check()

    assert report["knowledge_management"]["status"] == "available"
    assert report["reranker"]["status"] == "degraded"
    assert report["question_answering"]["status"] == "degraded"
    assert report["question_answering"]["reason"] == "RERANKER_DEGRADED"


async def test_worker_heartbeat_expiry_is_observable_at_capability_boundary() -> None:
    heartbeat = _Heartbeat({"status": "unavailable", "reason": "HEARTBEAT_EXPIRED"})
    checker = CapabilityChecker(
        Settings(security=SecuritySettings(internal_api_key="internal-only")),
        readiness_checker=_Ready(),
        worker_heartbeat=heartbeat,
    )

    report = await checker.check()

    assert report["worker"]["status"] == "unavailable"
    assert report["indexing"]["status"] == "unavailable"
