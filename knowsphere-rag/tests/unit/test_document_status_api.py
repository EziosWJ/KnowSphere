from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx

from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app


class _StatusService:
    async def get_status(self, *, knowledge_base_id: str, document_id: str):
        assert knowledge_base_id == "kb_status"
        assert document_id == "doc_status"
        now = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)
        return SimpleNamespace(
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            filename="guide.md",
            media_type="text/markdown",
            content_hash="a" * 64,
            status="running",
            active_index_version=3,
            active_chunk_count=None,
            metadata={"source": "fixture"},
            created_at=now,
            updated_at=now,
            index_version=SimpleNamespace(
                version=3,
                status="running",
                chunk_count=None,
                created_at=now,
            ),
            index_job=SimpleNamespace(
                job_id="job_status",
                document_id=document_id,
                status="running",
                attempts=2,
                queued_at=now,
                started_at=now,
                finished_at=None,
                error_code=None,
                error_stage=None,
                error_message=None,
            ),
        )

    async def get_job_status(self, *, job_id: str):
        assert job_id == "job_status"
        now = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)
        return SimpleNamespace(
            knowledge_base_id="kb_status",
            active_chunk_count=12,
            document_id="doc_status",
            filename="guide.md",
            media_type="text/markdown",
            content_hash="a" * 64,
            status="indexed",
            active_index_version=1,
            metadata={},
            created_at=now,
            updated_at=now,
            index_version=SimpleNamespace(
                version=2,
                status="failed",
                chunk_count=None,
                created_at=now,
            ),
            index_job=SimpleNamespace(
                job_id=job_id,
                document_id="doc_status",
                status="failed",
                attempts=3,
                queued_at=now,
                started_at=now,
                finished_at=now,
                error_code="DOCUMENT_PARSE_FAILED",
                error_stage="worker",
                error_message="文档解析失败",
                error=SimpleNamespace(
                    code="DOCUMENT_PARSE_FAILED",
                    stage="worker",
                    message="文档解析失败",
                ),
            )
        )


class _ReindexFailedStatusService(_StatusService):
    async def get_status(self, *, knowledge_base_id: str, document_id: str):
        assert knowledge_base_id == "kb_status"
        assert document_id == "doc_status"
        return await self.get_job_status(job_id="job_status")


class _UnknownStatusService(_StatusService):
    async def get_status(self, *, knowledge_base_id: str, document_id: str):
        value = await super().get_status(
            knowledge_base_id=knowledge_base_id, document_id=document_id
        )
        value.index_job.status = "paused"
        return value


async def test_document_status_api_returns_execution_projection_with_attempts_and_timestamps() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _StatusService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/knowledge-bases/kb_status/documents/doc_status",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_status"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["document_id"] == "doc_status"
    assert payload["knowledge_base_id"] == "kb_status"
    assert payload["status"] == "running"
    assert payload["active_index_version"] == 3
    assert payload["index_job"]["job_id"] == "job_status"
    assert payload["index_job"]["attempts"] == 2
    assert payload["index_job"]["started_at"] == "2026-08-18T12:00:00Z"
    assert payload["index_job"]["error"] is None
    assert response.headers["X-Request-ID"] == "req_status"


async def test_index_job_status_api_returns_safe_worker_error() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _StatusService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/index-jobs/job_status",
            headers={"X-API-Key": "test-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["job_id"] == "job_status"
    assert payload["document_id"] == "doc_status"
    assert payload["status"] == "failed"
    assert payload["attempts"] == 3
    assert payload["error"] == {
        "code": "DOCUMENT_PARSE_FAILED",
        "stage": "worker",
        "message": "文档解析失败",
    }


async def test_document_status_uses_latest_job_state_and_keeps_prior_active_chunks() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _ReindexFailedStatusService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/knowledge-bases/kb_status/documents/doc_status",
            headers={"X-API-Key": "test-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "failed"
    assert payload["active_index_version"] == 1
    assert payload["active_chunk_count"] == 12
    assert payload["index_version"]["version"] == 2
    assert payload["index_version"]["status"] == "failed"


async def test_document_status_rejects_unknown_execution_state_with_safe_error() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.document_service = _UnknownStatusService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/knowledge-bases/kb_status/documents/doc_status",
            headers={"X-API-Key": "test-key", "X-Request-ID": "req_unknown_status"},
        )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "req_unknown_status"
    assert response.json()["request_id"] == "req_unknown_status"
    assert response.json()["error"] == {
        "code": "DOCUMENT_EXECUTION_STATE_UNKNOWN",
        "message": "文档执行状态未知",
        "stage": "execution_state",
        "retryable": False,
        "details": {},
    }
