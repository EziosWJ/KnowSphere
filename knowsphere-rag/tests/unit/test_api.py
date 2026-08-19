from __future__ import annotations

from fastapi import Depends
import httpx

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app


class _Ready:
    async def check(self):
        return True, {"database": {"status": "ok"}, "pgvector": {"status": "ok"}, "models": {}}


class _NotReady:
    async def check(self):
        return False, {
            "database": {"status": "failed", "detail": "unavailable"},
            "pgvector": {"status": "failed", "detail": "unavailable"},
            "models": {},
        }


async def test_health_only_checks_process_liveness() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_ready_returns_dependency_results() -> None:
    app = create_app()
    app.state.readiness_checker = _Ready()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


async def test_ready_returns_503_when_dependency_is_unavailable() -> None:
    app = create_app()
    app.state.readiness_checker = _NotReady()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"


async def test_internal_api_key_dependency_rejects_missing_or_invalid_keys() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="expected-key")))

    @app.get("/v1/test", dependencies=[Depends(require_internal_api_key)])
    async def protected_probe() -> dict[str, str]:
        return {"status": "ok"}

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/v1/test")).status_code == 401
        assert (await client.get("/v1/test", headers={"X-API-Key": "wrong-key"})).status_code == 401
        assert (await client.get("/v1/test", headers={"X-API-Key": "expected-key"})).status_code == 200


async def test_incoming_request_id_is_preserved_for_cross_service_correlation() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    incoming = "req_from_go_123"

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health", headers={"X-Request-ID": incoming})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == incoming
