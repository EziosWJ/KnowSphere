"""知识库创建与查询用例。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.knowledge_base import KnowledgeBase, RagProfileReference


class KnowledgeBaseRepository(Protocol):
    async def profile_is_enabled(self, profile: RagProfileReference) -> bool: ...

    async def create(self, knowledge_base: KnowledgeBase) -> KnowledgeBase: ...

    async def register(
        self, knowledge_base: KnowledgeBase
    ) -> tuple[KnowledgeBase, bool]: ...

    async def update(self, knowledge_base: KnowledgeBase) -> KnowledgeBase: ...

    async def get(self, knowledge_base_id: str) -> KnowledgeBase | None: ...

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]: ...


class KnowledgeBaseDeletionRepository(Protocol):
    async def delete(self, knowledge_base_id: str) -> KnowledgeBase | None: ...


class ProfileNotFoundError(Exception):
    pass


class KnowledgeBaseConflictError(Exception):
    pass


class KnowledgeBaseNotFoundError(Exception):
    pass


class KnowledgeBaseNotEmptyError(Exception):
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

    async def register(
        self,
        *,
        knowledge_base_id: str | None,
        name: str,
        description: str | None,
        default_rag_profile: RagProfileReference,
    ) -> tuple[KnowledgeBase, bool]:
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("知识库名称不能为空")
        if knowledge_base_id is not None:
            knowledge_base_id = knowledge_base_id.strip()
            if not knowledge_base_id:
                raise ValueError("knowledge_base_id 不能为空")
            if not knowledge_base_id.startswith("kb_"):
                raise ValueError("knowledge_base_id 必须以 kb_ 开头")
        if not await self._repository.profile_is_enabled(default_rag_profile):
            raise ProfileNotFoundError
        now = datetime.now(UTC)
        knowledge_base = KnowledgeBase(
            knowledge_base_id=(knowledge_base_id.strip() if knowledge_base_id else new_prefixed_ulid("kb_")),
            name=normalized_name,
            description=description.strip() if description else None,
            status="enabled",
            default_rag_profile=default_rag_profile,
            created_at=now,
            updated_at=now,
        )
        return await self._repository.register(knowledge_base)

    async def update(
        self,
        *,
        knowledge_base_id: str,
        name: str,
        description: str | None,
        default_rag_profile: RagProfileReference,
    ) -> tuple[KnowledgeBase, bool]:
        normalized_id = knowledge_base_id.strip()
        normalized_name = name.strip()
        if not normalized_id:
            raise ValueError("knowledge_base_id 不能为空")
        if not normalized_id.startswith("kb_"):
            raise ValueError("knowledge_base_id 必须以 kb_ 开头")
        if not normalized_name:
            raise ValueError("知识库名称不能为空")
        if not await self._repository.profile_is_enabled(default_rag_profile):
            raise ProfileNotFoundError
        existing = await self._repository.get(normalized_id)
        if existing is None:
            return await self.register(
                knowledge_base_id=normalized_id,
                name=normalized_name,
                description=description,
                default_rag_profile=default_rag_profile,
            )
        knowledge_base = KnowledgeBase(
            knowledge_base_id=normalized_id,
            name=normalized_name,
            description=description.strip() if description else None,
            status=existing.status,
            default_rag_profile=default_rag_profile,
            created_at=existing.created_at,
            updated_at=datetime.now(UTC),
            active_index_version=existing.active_index_version,
            embedding_model_alias=existing.embedding_model_alias,
            embedding_dimension=existing.embedding_dimension,
        )
        return await self._repository.update(knowledge_base), False

    async def get(self, knowledge_base_id: str) -> KnowledgeBase:
        knowledge_base = await self._repository.get(knowledge_base_id)
        if knowledge_base is None:
            raise KnowledgeBaseNotFoundError
        return knowledge_base

    async def list(self, *, limit: int, offset: int) -> list[KnowledgeBase]:
        return await self._repository.list(limit=limit, offset=offset)

    async def delete(self, *, knowledge_base_id: str) -> KnowledgeBase | None:
        normalized_id = knowledge_base_id.strip()
        if not normalized_id:
            raise ValueError("knowledge_base_id 不能为空")
        existing = await self._repository.get(normalized_id)
        if existing is None or existing.status == "deleted":
            return existing
        deletion_repository = self._repository
        if not hasattr(deletion_repository, "delete"):
            raise RuntimeError("知识库删除仓储不可用")
        return await deletion_repository.delete(normalized_id)  # type: ignore[attr-defined]
