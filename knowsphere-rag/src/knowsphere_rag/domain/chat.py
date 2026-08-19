"""非流式问答及服务端校验后的请求级引用。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Citation:
    citation_id: str
    document_id: str
    chunk_id: str
    page: int | None
    title: str | None


@dataclass(frozen=True)
class ChatResult:
    request_id: str
    status: str
    answer: str
    citations: list[Citation]
    reranker_degraded: bool
    usage: dict[str, Any]
    timings_ms: dict[str, float]
    finish_reason: str
    invalid_citation_ids: list[str]
