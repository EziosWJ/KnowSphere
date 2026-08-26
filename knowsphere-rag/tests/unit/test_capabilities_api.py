from __future__ import annotations

import httpx

from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.main import create_app


class _Capabilities:
    async def check(self) -> dict[str, dict[str, str]]:
        return {
            "knowledge_management": {"status": "available", "reason": "FOUNDATION_READY"},
            "indexing": {"status": "unavailable", "reason": "EMBEDDING_NOT_CONFIGURED"},
            "question_answering": {"status": "unavailable", "reason": "CHAT_NOT_CONFIGURED"},
            "worker": {"status": "unavailable", "reason": "HEARTBEAT_EXPIRED"},
            "reranker": {"status": "unavailable", "reason": "RERANKER_NOT_CONFIGURED"},
        }


async def test_capability_api_requires_internal_auth_and_returns_safe_status_view() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="internal-only")))
    app.state.capability_checker = _Capabilities()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        unauthorized = await client.get("/v1/capabilities")
        response = await client.get(
            "/v1/capabilities",
            headers={"X-API-Key": "internal-only", "X-Request-ID": "req-capability"},
        )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    payload = response.json()
    assert payload["capabilities"]["knowledge_management"]["status"] == "available"
    assert payload["capabilities"]["worker"]["reason"] == "HEARTBEAT_EXPIRED"
    assert "internal-only" not in response.text
    assert "http://" not in response.text
    assert response.headers["X-Request-ID"] == "req-capability"


async def test_capability_api_contract_exposes_all_five_independent_capabilities() -> None:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="internal-only")))
    app.state.capability_checker = _Capabilities()

    paths = app.openapi()["paths"]

    assert "/v1/capabilities" in paths
    assert set(paths["/v1/capabilities"]) == {"get"}
    assert paths["/v1/capabilities"]["get"]["security"] == [{"APIKeyHeader": []}]
    response_schema = paths["/v1/capabilities"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert response_schema["$ref"].endswith("/CapabilityReportResponse")
    schema = app.openapi()["components"]["securitySchemes"]["APIKeyHeader"]
    assert schema == {"type": "apiKey", "in": "header", "name": "X-API-Key"}

    components = app.openapi()["components"]["schemas"]
    capability_set = components["CapabilitySetResponse"]
    assert set(capability_set["properties"]) == {
        "knowledge_management",
        "indexing",
        "question_answering",
        "worker",
        "reranker",
    }
    assert capability_set["required"] == [
        "knowledge_management",
        "indexing",
        "question_answering",
        "worker",
        "reranker",
    ]

    status = components["CapabilityStatusResponse"]
    assert status["additionalProperties"] is False
    assert status["required"] == ["status", "reason"]
    assert status["properties"]["status"]["enum"] == [
        "available",
        "unavailable",
        "degraded",
    ]
    assert status["properties"]["missing"]["anyOf"][0]["items"]["enum"] == [
        "base_url",
        "model",
        "api_key",
        "health_url",
    ]
