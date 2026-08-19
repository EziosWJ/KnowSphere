"""显式连接开发 PostgreSQL 的知识库仓储测试。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import asyncpg
import pytest

from knowsphere_rag.application.knowledge_bases import KnowledgeBaseConflictError
from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.knowledge_base import (
    DEFAULT_RAG_PROFILE_ID,
    DEFAULT_RAG_PROFILE_VERSION,
    KnowledgeBase,
    RagProfileReference,
)
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.infrastructure.knowledge_base_repository import PostgresKnowledgeBaseRepository


async def test_knowledge_base_repository_persists_rag_data_only() -> None:
    settings = load_settings()
    repository = PostgresKnowledgeBaseRepository(settings.database)
    knowledge_base = KnowledgeBase(
        knowledge_base_id=new_prefixed_ulid("kb_"),
        name=f"知识库仓储集成测试-{new_prefixed_ulid('test_')}",
        description=None,
        status="enabled",
        default_rag_profile=RagProfileReference(
            profile_id=DEFAULT_RAG_PROFILE_ID,
            version=DEFAULT_RAG_PROFILE_VERSION,
        ),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    try:
        assert await repository.profile_is_enabled(knowledge_base.default_rag_profile)
        created = await repository.create(knowledge_base)
        assert created.knowledge_base_id == knowledge_base.knowledge_base_id
        assert (await repository.get(knowledge_base.knowledge_base_id)) is not None
        with pytest.raises(KnowledgeBaseConflictError):
            await repository.create(knowledge_base)
    finally:
        connection = await asyncpg.connect(
            settings.database.asyncpg_url(), timeout=settings.database.connect_timeout_seconds
        )
        try:
            await connection.execute(
                "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1",
                knowledge_base.knowledge_base_id,
            )
        finally:
            await connection.close()


async def test_upstream_registration_and_update_are_idempotent_by_stable_id() -> None:
    settings = load_settings()
    repository = PostgresKnowledgeBaseRepository(settings.database)
    knowledge_base = KnowledgeBase(
        knowledge_base_id=new_prefixed_ulid("kb_"),
        name=f"上游幂等注册-{new_prefixed_ulid('test_')}",
        description="初始投影",
        status="enabled",
        default_rag_profile=RagProfileReference(
            profile_id=DEFAULT_RAG_PROFILE_ID,
            version=DEFAULT_RAG_PROFILE_VERSION,
        ),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    try:
        created, was_created = await repository.register(knowledge_base)
        same, was_created_again = await repository.register(knowledge_base)

        assert was_created is True
        assert was_created_again is False
        assert same.knowledge_base_id == created.knowledge_base_id
        with pytest.raises(KnowledgeBaseConflictError):
            await repository.register(replace(knowledge_base, description="冲突投影"))

        updated = await repository.update(replace(knowledge_base, name="上游更新后的投影"))
        assert updated.knowledge_base_id == knowledge_base.knowledge_base_id
        assert updated.name == "上游更新后的投影"
    finally:
        connection = await asyncpg.connect(
            settings.database.asyncpg_url(), timeout=settings.database.connect_timeout_seconds
        )
        try:
            await connection.execute(
                "DELETE FROM rag.knowledge_base WHERE knowledge_base_id = $1",
                knowledge_base.knowledge_base_id,
            )
        finally:
            await connection.close()
