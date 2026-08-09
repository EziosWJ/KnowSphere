from __future__ import annotations

from datetime import UTC, datetime

import httpx

from knowsphere_rag.application.knowledge_bases import KnowledgeBaseConflictError, KnowledgeBaseService
from knowsphere_rag.bootstrap.config import SecuritySettings, Settings
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.main import create_app


class _Repository:
    def __init__(self) -> None:
        self.items: dict[str, KnowledgeBase] = {}
        self.names: set[str] = set()

    async def profile_is_enabled(self, profile: RagProfileReference) -> bool:
        return (profile.profile_id, profile.version) == (
            DEFAULT_RAG_PROFILE_ID,
            DEFAULT_RAG_PROFILE_VERSION,
        )

    async def create(self, knowledge_base: KnowledgeBase) -> KnowledgeBase:
        if knowledge_base.name in self.names:
            raise KnowledgeBaseConflictError
        now = datetime.now(UTC)
        stored = KnowledgeBase(
            knowledge_base_id=knowledge_base.knowledge_base_id,
            name=knowledge_base.name,
            description=knowledge_base.description,
            status=knowledge_base.status,
            default_rag_profile=knowledge_base.default_rag_profile,
            created_at=now,
            updated_at=now,
        )
        self.items[stored.knowledge_base_id] = stored
        self.names.add(stored.name)
        return stored

    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None:
        return self.items.get(knowledge_base_id)

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]:
        return list(self.items.values())[offset : offset + limit]


def _client() -> httpx.AsyncClient:
    app = create_app(Settings(security=SecuritySettings(internal_api_key="test-key")))
    app.state.knowledge_base_service = KnowledgeBaseService(_Repository())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_create_and_query_knowledge_base_with_prefixed_ids() -> None:
    async with _client() as client:
        created = await client.post(
            "/v1/knowledge-bases",
            headers={"X-API-Key": "test-key"},
            json={"name": "政策库", "description": "验收资料"},
        )

        assert created.status_code == 201
        assert created.headers["X-Request-ID"].startswith("req_")
        body = created.json()
        assert body["knowledge_base_id"].startswith("kb_")
        assert body["default_rag_profile"] == {
            "profile_id": DEFAULT_RAG_PROFILE_ID,
            "version": DEFAULT_RAG_PROFILE_VERSION,
        }

        queried = await client.get(
            f"/v1/knowledge-bases/{body['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
        )

    assert queried.status_code == 200
    assert queried.json()["name"] == "政策库"


async def test_create_rejects_missing_profile_and_duplicate_resource() -> None:
    async with _client() as client:
        invalid_profile = await client.post(
            "/v1/knowledge-bases",
            headers={"X-API-Key": "test-key"},
            json={
                "name": "无效配置库",
                "default_rag_profile": {"profile_id": "profile_missing", "version": 1},
            },
        )
        assert invalid_profile.status_code == 422
        assert invalid_profile.json()["error"]["code"] == "RAG_PROFILE_NOT_FOUND"

        payload = {"name": "重复知识库"}
        assert (
            await client.post("/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload)
        ).status_code == 201
        duplicate = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )

    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "KNOWLEDGE_BASE_CONFLICT"


async def test_internal_api_key_and_error_contract_are_enforced() -> None:
    async with _client() as client:
        response = await client.get("/v1/knowledge-bases")

    assert response.status_code == 401
    assert response.headers["X-Request-ID"].startswith("req_")
    assert response.json() == {
        "request_id": response.headers["X-Request-ID"],
        "error": {
            "code": "UNAUTHORIZED",
            "message": "无效的 API Key",
            "stage": "authentication",
            "details": {},
        },
    }

