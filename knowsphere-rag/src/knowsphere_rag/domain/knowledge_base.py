"""知识库与 RAG Profile 的领域数据。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


DEFAULT_RAG_PROFILE_ID = "profile_01J5P1D5RAGDEFAULT0000000"
DEFAULT_RAG_PROFILE_VERSION = 1


@dataclass(frozen=True)
class RagProfileReference:
    profile_id: str
    version: int


@dataclass(frozen=True)
class KnowledgeBase:
    knowledge_base_id: str
    name: str
    description: str | None
    status: str
    default_rag_profile: RagProfileReference
    created_at: datetime
    updated_at: datetime
    active_index_version: int = 1
    embedding_model_alias: str = "default"
    embedding_dimension: int | None = None
