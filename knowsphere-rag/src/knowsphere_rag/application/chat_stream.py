"""Haystack 问答 Pipeline 的 SSE 事件输送。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from haystack.dataclasses import StreamingChunk

from knowsphere_rag.application.chat import AnswerPipelineFactory
from knowsphere_rag.application.retrieval import RetrievalService
from knowsphere_rag.domain.retrieval import RetrievalResult
from knowsphere_rag.infrastructure.model_clients import ModelClientError


class ChatStreamService:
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

    async def events(
        self,
        *,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        async def event_sink(name: str, value: Any) -> None:
            await queue.put((name, value))

        async def token_sink(chunk: StreamingChunk) -> None:
            if chunk.content:
                await queue.put(("token", chunk.content))

        async def execute() -> None:
            try:
                output = await self._pipeline.run_async(
                    data={
                        "retrieval": {
                            "request_id": request_id,
                            "query": query,
                            "knowledge_base_ids": knowledge_base_ids,
                            "metadata_filter": metadata_filter,
                            "debug": debug,
                            "event_sink": event_sink,
                        },
                        "context": {"event_sink": event_sink},
                        "answer_generator": {"streaming_callback": token_sink},
                    },
                    include_outputs_from={"evidence_gate", "citation_validator"},
                )
                if not output["evidence_gate"]["sufficient"]:
                    await queue.put(("token", self._insufficient_answer))
                    await queue.put(("insufficient_done", None))
                else:
                    await queue.put(("done", output["citation_validator"]))
            except Exception as exc:
                await queue.put(("error", exc))

        task = asyncio.create_task(execute())
        yield "status", {"request_id": request_id, "stage": "retrieval"}
        try:
            while True:
                name, value = await queue.get()
                if name == "retrieval":
                    result: RetrievalResult = value
                    yield "retrieval", {
                        "request_id": request_id,
                        "candidates": [
                            {
                                "chunk_id": item.chunk_id,
                                "document_id": item.document_id,
                                "vector_score": item.vector_score,
                            }
                            for item in result.candidates
                        ],
                        **({"debug": result.debug} if debug and result.debug else {}),
                    }
                elif name == "rerank":
                    result = value
                    yield "rerank", {
                        "request_id": request_id,
                        "degraded": result.reranker_degraded,
                        "candidates": [
                            {"chunk_id": item.chunk_id, "rerank_score": item.rerank_score}
                            for item in result.candidates
                        ],
                    }
                elif name == "citation":
                    yield "citation", {"request_id": request_id, "citations": value}
                elif name == "token":
                    yield "token", {"request_id": request_id, "token": value}
                elif name == "insufficient_done":
                    yield "done", {
                        "request_id": request_id,
                        "citations": [],
                        "usage": {},
                        "timings_ms": {},
                        "finish_reason": "insufficient_evidence",
                    }
                    return
                elif name == "done":
                    yield "done", {
                        "request_id": request_id,
                        "citations": [item.__dict__ for item in value["citations"]],
                        "usage": value["usage"],
                        "timings_ms": {},
                        "finish_reason": "stop",
                        "invalid_citation_ids": value["invalid_citation_ids"],
                    }
                    return
                elif name == "error":
                    if isinstance(value, ModelClientError):
                        raise value
                    if "answer_generator" in str(value).lower() or "openai" in str(value).lower():
                        raise ModelClientError("chat", "Chat 服务不可用或响应无效") from value
                    raise value
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
