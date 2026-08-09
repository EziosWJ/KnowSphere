"""文档、文档索引版本与持久化索引任务领域对象。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from knowsphere_rag.domain.knowledge_base import RagProfileReference


@dataclass(frozen=True)
class Document:
    document_id: str
    knowledge_base_id: str
    filename: str
    media_type: str
    content_hash: str
    storage_path: str
    rag_profile: RagProfileReference
    status: str
    active_index_version: int | None
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DocumentIndexVersion:
    document_id: str
    version: int
    rag_profile: RagProfileReference
    content_hash: str
    status: str
    chunk_count: int | None = None
    knowledge_base_index_version: int = 1


@dataclass(frozen=True)
class IndexJob:
    job_id: str
    document_id: str
    document_index_version: int
    status: str


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    document_index_version: int
    ordinal: int
    content: str
    metadata: dict[str, Any]
    embedding: list[float]


@dataclass(frozen=True)
class ClaimedIndexJob:
    job: IndexJob
    document: Document
    index_version: DocumentIndexVersion
    index_config: dict[str, Any]


@dataclass(frozen=True)
class DocumentSubmission:
    document: Document
    index_version: DocumentIndexVersion
    job: IndexJob
    created: bool
