"""Haystack 问答 Pipeline 的非流式领域结果映射。"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol

from haystack import AsyncPipeline

from knowsphere_rag.application.retrieval import (
    IncompatibleKnowledgeBaseIndexesError,
    KnowledgeBaseIndexesUnavailableError,
    RetrievalService,
)
from knowsphere_rag.application.deadline import RequestBudget, RequestBudgetExceeded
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
        request_budget_seconds: float = 60,
        cleanup_margin_seconds: float = 1,
        model_stage_timeout_seconds: float = 30,
    ) -> None:
        self._retrieval = retrieval
        self._pipeline = pipelines.answer_pipeline(retrieval)
        self._insufficient_answer = insufficient_answer
        self._request_budget_seconds = request_budget_seconds
        self._cleanup_margin_seconds = cleanup_margin_seconds
        self._model_stage_timeout_seconds = model_stage_timeout_seconds

    async def answer(
        self,
        *,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
        deadline: float | None = None,
    ) -> ChatResult:
        budget = (
            RequestBudget(deadline=deadline, cleanup_margin_seconds=self._cleanup_margin_seconds)
            if deadline is not None
            else RequestBudget.local(
                configured_budget_seconds=self._request_budget_seconds,
                cleanup_margin_seconds=self._cleanup_margin_seconds,
            )
        )
        timeout = budget.remaining_seconds()
        if timeout <= 0:
            raise RequestBudgetExceeded("request")
        started = time.perf_counter()
        try:
            output = await asyncio.wait_for(
                self._pipeline.run_async(
                    data={
                        "retrieval": {
                            "request_id": request_id,
                            "query": query,
                            "knowledge_base_ids": knowledge_base_ids,
                            "metadata_filter": metadata_filter,
                            "debug": debug,
                            "deadline": budget.deadline,
                            "stage_cap_seconds": self._model_stage_timeout_seconds,
                            "cleanup_margin_seconds": self._cleanup_margin_seconds,
                        },
                        "answer_prompt": {
                            "deadline": budget.deadline,
                            "stage_cap_seconds": self._model_stage_timeout_seconds,
                            "cleanup_margin_seconds": self._cleanup_margin_seconds,
                        },
                    },
                    include_outputs_from={"retrieval", "evidence_gate", "citation_validator"},
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            raise RequestBudgetExceeded("request") from exc
        except RequestBudgetExceeded:
            raise
        except ModelClientError:
            raise
        except Exception as exc:
            unavailable = _find_nested_error(exc, KnowledgeBaseIndexesUnavailableError)
            if unavailable is not None:
                raise unavailable from exc
            if _contains_incompatible_index_error(exc):
                raise _unwrap_incompatible_index_error(exc) from exc
            if "answer_generator" in str(exc).lower() or "openai" in str(exc).lower():
                raise ModelClientError("chat", "Chat 服务不可用或响应无效") from exc
            raise
        total = round((time.perf_counter() - started) * 1000, 2)
        retrieval = output.get("retrieval", {}).get("result")
        reranker_degraded = bool(getattr(retrieval, "reranker_degraded", False))
        if not output["evidence_gate"]["sufficient"]:
            return ChatResult(
                request_id=request_id,
                status="insufficient",
                answer=self._insufficient_answer,
                citations=[],
                reranker_degraded=reranker_degraded,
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
            reranker_degraded=reranker_degraded,
            usage=validated["usage"],
            timings_ms={"total": total},
            finish_reason="stop",
            invalid_citation_ids=validated["invalid_citation_ids"],
        )


def _contains_incompatible_index_error(error: BaseException) -> bool:
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, IncompatibleKnowledgeBaseIndexesError):
            return True
        current = current.__cause__ or current.__context__
    return "联合检索要求相同的 RAG Profile" in str(error)


def _unwrap_incompatible_index_error(error: BaseException) -> IncompatibleKnowledgeBaseIndexesError:
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, IncompatibleKnowledgeBaseIndexesError):
            return current
        current = current.__cause__ or current.__context__
    return IncompatibleKnowledgeBaseIndexesError("联合检索要求相同的 RAG Profile、Embedding 模型别名和维度")


def _find_nested_error(error: BaseException, error_type: type[BaseException]) -> BaseException | None:
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, error_type):
            return current
        current = current.__cause__ or current.__context__
    return None
