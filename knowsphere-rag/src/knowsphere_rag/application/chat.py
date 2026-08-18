"""Haystack 问答 Pipeline 的非流式领域结果映射。"""

from __future__ import annotations

import time
from typing import Any, Protocol

from haystack import AsyncPipeline

from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.domain.chat import ChatResult
from knowsphere_rag.infrastructure.model_clients import ModelClientError


class AnswerPipelineFactory(Protocol):
    def answer_pipeline(self, retrieval_service: Any) -> AsyncPipeline: ...


class ChatService:
    def __init__(
        self,
        retrieval: RetrievalService,
        pipelines: AnswerPipelineFactory,
        *,
        insufficient_answer: str,
    ) -> None:
        self._retrieval = retrieval
        self._pipeline = pipelines.answer_pipeline(retrieval)
        self._insufficient_answer = insufficient_answer

    async def answer(
        self,
        *,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
    ) -> ChatResult:
        started = time.perf_counter()
        try:
            output = await self._pipeline.run_async(
                data={
                    "retrieval": {
                        "request_id": request_id,
                        "query": query,
                        "knowledge_base_ids": knowledge_base_ids,
                        "metadata_filter": metadata_filter,
                        "debug": debug,
                    },
                },
                include_outputs_from={"evidence_gate", "citation_validator"},
            )
        except ModelClientError:
            raise
        except Exception as exc:
            if "answer_generator" in str(exc).lower() or "openai" in str(exc).lower():
                raise ModelClientError("chat", "Chat 服务不可用或响应无效") from exc
            raise
        total = round((time.perf_counter() - started) * 1000, 2)
        if not output["evidence_gate"]["sufficient"]:
            return ChatResult(
                request_id=request_id,
                status="insufficient",
                answer=self._insufficient_answer,
                citations=[],
                usage={},
                timings_ms={"total": total},
                finish_reason="insufficient_evidence",
                invalid_citation_ids=[],
            )
        validated = output["citation_validator"]
        return ChatResult(
            request_id=request_id,
            status="answered",
            answer=validated["answer"],
            citations=validated["citations"],
            usage=validated["usage"],
            timings_ms={"total": total},
            finish_reason="stop",
            invalid_citation_ids=validated["invalid_citation_ids"],
        )
