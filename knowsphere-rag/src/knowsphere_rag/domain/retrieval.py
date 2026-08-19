"""独立检索接口的领域结果与活动索引上下文。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ActiveKnowledgeBaseIndex:
    knowledge_base_id: str
    index_version: int
    embedding_model_alias: str
    embedding_dimension: int | None
    rag_profile_id: str
    rag_profile_version: int
    retrieval_config: dict[str, Any]
    generation_config: dict[str, Any]
    active_document_version_keys: tuple[str, ...] = ()
    active_document_claim_tokens: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalCandidate:
    chunk_id: str
    document_id: str
    content: str
    metadata: dict[str, Any]
    vector_score: float
    rerank_score: float | None = None


@dataclass(frozen=True)
class RetrievalResult:
    status: str
    candidates: list[RetrievalCandidate]
    reranker_degraded: bool
    debug: dict[str, Any] | None
    context_max_tokens: int = 6000
    original_query: str = ""
