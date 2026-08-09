"""POST SSE 问答接口。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from knowsphere_rag.api.auth import require_internal_api_key
from knowsphere_rag.api.chat import ChatRequest
from knowsphere_rag.application.chat_stream import ChatStreamService
from knowsphere_rag.infrastructure.model_clients import ModelClientError


router = APIRouter(prefix="/v1/chat", tags=["chat"], dependencies=[Depends(require_internal_api_key)])


async def _service(request: Request) -> ChatStreamService:
    return request.app.state.chat_stream_service


@router.post("/stream")
async def stream_chat(
    body: ChatRequest, request: Request, service: ChatStreamService = Depends(_service)
) -> StreamingResponse:
    return StreamingResponse(_event_source(request, body, service), media_type="text/event-stream")


async def _event_source(request: Request, body: ChatRequest, service: ChatStreamService) -> AsyncIterator[str]:
    yield ": heartbeat\n\n"
    try:
        events = service.events(
            request_id=request.state.request_id,
            query=body.query,
            knowledge_base_ids=body.knowledge_base_ids,
            metadata_filter=body.metadata_filter,
            debug=body.debug,
        )
        async for name, data in events:
            if await request.is_disconnected():
                await events.aclose()
                return
            yield _event(name, data)
    except ModelClientError as error:
        yield _event("error", {
            "request_id": request.state.request_id,
            "error": {"code": "MODEL_UNAVAILABLE", "stage": error.stage, "message": str(error)},
        })
    except ValueError as error:
        yield _event("error", {
            "request_id": request.state.request_id,
            "error": {"code": "VALIDATION_ERROR", "stage": "api", "message": str(error)},
        })


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
