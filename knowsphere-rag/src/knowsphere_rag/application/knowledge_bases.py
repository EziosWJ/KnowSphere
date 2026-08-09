"""知识库创建与查询用例。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference


class KnowledgeBaseRepository(Protocol):
    async def profile_is_enabled(self, profile: RagProfileReference) -> bool: ...

    async def create(self, knowledge_base: KnowledgeBase) -> KnowledgeBase: ...

    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None: ...

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]: ...


class ProfileNotFoundError(Exception):
    pass


class KnowledgeBaseConflictError(Exception):
    pass


class KnowledgeBaseNotFoundError(Exception):
    pass


class KnowledgeBaseService:
    def __init__(self, repository: KnowledgeBaseRepository) -> None:
        self._repository = repository

    async def create(
        self,
        *,
        name: str,
        description: str | None,
        default_rag_profile: RagProfileReference,
    ) -> KnowledgeBase:
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("知识库名称不能为空")
        if not await self._repository.profile_is_enabled(default_rag_profile):
            raise ProfileNotFoundError
        knowledge_base = KnowledgeBase(
            knowledge_base_id=new_prefixed_ulid("kb_"),
            name=normalized_name,
            description=description.strip() if description else None,
            status="enabled",
            default_rag_profile=default_rag_profile,
            # 仓储使用数据库时间，临时值不会持久化到响应。
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        return await self._repository.create(knowledge_base)

    async def get(self, knowledge_base_id: str) -> KnowledgeBase:
        knowledge_base = await self._repository.get(knowledge_base_id)
        if knowledge_base is None:
            raise KnowledgeBaseNotFoundError
        return knowledge_base

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]:
        return await self._repository.list(limit=limit, offset=offset)
