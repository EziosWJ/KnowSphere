"""不依赖 BaseHTTPMiddleware 的请求 ID 传播。"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from knowsphere_rag.domain.ids import new_prefixed_ulid


def _valid_request_id(value: str | None) -> bool:
    if not value or len(value) > 128:
        return False
    return all("!" <= char <= "~" for char in value)


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        incoming_request_id = next(
            (value.decode("latin-1") for key, value in scope.get("headers", []) if key == b"x-request-id"),
            None,
        )
        request_id = incoming_request_id if _valid_request_id(incoming_request_id) else new_prefixed_ulid("req_")
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [header for header in message.get("headers", []) if header[0] != b"x-request-id"]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, send_with_request_id)
