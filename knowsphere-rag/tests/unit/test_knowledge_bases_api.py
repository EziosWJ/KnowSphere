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

    async def register(self, knowledge_base: KnowledgeBase) -> tuple[KnowledgeBase, bool]:
        existing = self.items.get(knowledge_base.knowledge_base_id)
        if existing is not None:
            if (
                existing.name != knowledge_base.name
                or existing.description != knowledge_base.description
                or existing.default_rag_profile != knowledge_base.default_rag_profile
            ):
                raise KnowledgeBaseConflictError
            return existing, False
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
        return stored, True

    async def update(self, knowledge_base: KnowledgeBase) -> KnowledgeBase:
        if knowledge_base.knowledge_base_id not in self.items:
            raise KeyError(knowledge_base.knowledge_base_id)
        stored = KnowledgeBase(
            knowledge_base_id=knowledge_base.knowledge_base_id,
            name=knowledge_base.name,
            description=knowledge_base.description,
            status=knowledge_base.status,
            default_rag_profile=knowledge_base.default_rag_profile,
            created_at=self.items[knowledge_base.knowledge_base_id].created_at,
            updated_at=datetime.now(UTC),
        )
        self.items[stored.knowledge_base_id] = stored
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
            "retryable": False,
            "details": {},
        },
    }


async def test_upstream_id_registration_is_idempotent_and_rejects_content_conflict() -> None:
    async with _client() as client:
        payload = {
            "knowledge_base_id": "kb_01J5P1D5UPSTREAM0000000000",
            "name": "上游注册库",
            "description": "由 Go 产品层拥有",
        }
        first = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        same = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        conflict = await client.post(
            "/v1/knowledge-bases",
            headers={"X-API-Key": "test-key"},
            json={**payload, "description": "内容已改变"},
        )

    assert first.status_code == 201
    assert first.json()["knowledge_base_id"] == payload["knowledge_base_id"]
    assert same.status_code == 200
    assert same.json()["knowledge_base_id"] == payload["knowledge_base_id"]
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "KNOWLEDGE_BASE_CONFLICT"


async def test_upstream_projection_can_be_updated_by_stable_id() -> None:
    async with _client() as client:
        payload = {
            "knowledge_base_id": "kb_01J5P1D5UPDATE00000000000",
            "name": "待更新库",
        }
        created = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        updated = await client.put(
            f"/v1/knowledge-bases/{payload['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
            json={"name": "已更新库", "description": "最新描述"},
        )

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["name"] == "已更新库"
    assert updated.json()["description"] == "最新描述"


async def test_ordinary_update_can_explicitly_clear_description() -> None:
    async with _client() as client:
        payload = {
            "knowledge_base_id": "kb_01J5P1D5CLEARUPDATE00000000",
            "name": "清除说明的库",
            "description": "待清除",
        }
        created = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        cleared = await client.put(
            f"/v1/knowledge-bases/{payload['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
            json={"description": None},
        )

    assert created.status_code == 201
    assert cleared.status_code == 200
    assert cleared.json()["description"] is None
    assert cleared.json()["default_rag_profile"] == created.json()["default_rag_profile"]


async def test_ordinary_update_preserves_profile_and_rejects_profile_switch() -> None:
    async with _client() as client:
        payload = {
            "knowledge_base_id": "kb_01J5P1D5PROFILE00000000000",
            "name": "保留 Profile 的库",
            "description": "原始说明",
        }
        created = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        updated = await client.put(
            f"/v1/knowledge-bases/{payload['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
            json={"name": "只改名称"},
        )
        profile_switch = await client.put(
            f"/v1/knowledge-bases/{payload['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
            json={
                "name": "不应切换",
                "default_rag_profile": {"profile_id": "profile_other", "version": 1},
            },
        )

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["default_rag_profile"] == created.json()["default_rag_profile"]
    assert updated.json()["description"] == "原始说明"
    assert profile_switch.status_code == 422
    assert profile_switch.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_ordinary_update_rejects_empty_payload() -> None:
    async with _client() as client:
        payload = {
            "knowledge_base_id": "kb_01J5P1D5EMPTYUPDATE000000000",
            "name": "不应空更新的库",
        }
        created = await client.post(
            "/v1/knowledge-bases", headers={"X-API-Key": "test-key"}, json=payload
        )
        empty = await client.put(
            f"/v1/knowledge-bases/{payload['knowledge_base_id']}",
            headers={"X-API-Key": "test-key"},
            json={},
        )

    assert created.status_code == 201
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "VALIDATION_ERROR"
