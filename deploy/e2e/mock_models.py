"""可控的 OpenAI-compatible Mock 模型服务。

该服务只用于 T9 的 Compose 验收。它不会被生产 Compose 或业务代码自动
启用；所有响应都带有 ``provider=mock``，避免把测试结果误报为真实模型能力。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


EMBEDDING_DIMENSION = 1024
_MODES = ("embedding", "chat", "rerank")
_VALID_MODES = {"ok", "error", "delay"}


class MockModelState:
    """线程安全的 Mock 故障控制状态。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._modes = {name: "ok" for name in _MODES}
        self._delays = {name: 0.0 for name in _MODES}

    def configure(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if not payload:
                self._modes = {name: "ok" for name in _MODES}
                self._delays = {name: 0.0 for name in _MODES}
            for name in _MODES:
                value = payload.get(name)
                if value is not None:
                    mode = str(value).strip().lower()
                    if mode not in _VALID_MODES:
                        raise ValueError(f"{name} mode must be one of: {', '.join(sorted(_VALID_MODES))}")
                    self._modes[name] = mode
                delay = payload.get(f"{name}_delay_seconds")
                if delay is not None:
                    parsed = float(delay)
                    if parsed < 0 or parsed > 60:
                        raise ValueError(f"{name}_delay_seconds must be between 0 and 60")
                    self._delays[name] = parsed
                    if parsed > 0 and name not in payload:
                        self._modes[name] = "delay"
            modes = dict(self._modes)
            delays = dict(self._delays)
        return {
            "provider": "mock",
            "model_contract": "openai-compatible",
            **modes,
            **{f"{name}_delay_seconds": delays[name] for name in _MODES},
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provider": "mock",
                "model_contract": "openai-compatible",
                **self._modes,
                **{
                    f"{name}_delay_seconds": self._delays[name]
                    for name in _MODES
                },
            }

    def before_call(self, stage: str) -> None:
        with self._lock:
            mode = self._modes[stage]
            delay = self._delays[stage]
        if mode == "error":
            raise MockModelError(stage, "configured mock model failure")
        if mode == "delay" and delay > 0:
            time.sleep(delay)


class MockModelError(RuntimeError):
    def __init__(self, stage: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage


class MockModelServer(ThreadingHTTPServer):
    """创建 Mock HTTP 服务；测试可传入 ``("127.0.0.1", 0)`` 获取随机端口。"""

    allow_reuse_address = True

    def __init__(self, address: tuple[str, int]) -> None:
        self.state = MockModelState()
        super().__init__(address, _MockModelHandler)


class _MockModelHandler(BaseHTTPRequestHandler):
    server: MockModelServer

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path not in {"/health", "/ready", "/__mock__/identity"}:
            self._write_json(404, {"error": {"code": "NOT_FOUND", "provider": "mock"}})
            return
        self._write_json(200, self.server.state.snapshot())

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        try:
            payload = self._read_json()
            if self.path == "/__mock__/mode":
                self._write_json(200, self.server.state.configure(payload))
                return
            if self.path == "/v1/embeddings":
                self._handle_embeddings(payload)
                return
            if self.path == "/v1/chat/completions":
                self._handle_chat(payload)
                return
            if self.path == "/v1/rerank":
                self._handle_rerank(payload)
                return
            self._write_json(404, {"error": {"code": "NOT_FOUND", "provider": "mock"}})
        except MockModelError as exc:
            self._write_json(
                503,
                {
                    "error": {
                        "code": "MOCK_MODEL_ERROR",
                        "message": str(exc),
                        "stage": exc.stage,
                        "provider": "mock",
                    }
                },
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            self._write_json(
                400,
                {
                    "error": {
                        "code": "MOCK_REQUEST_INVALID",
                        "message": str(exc),
                        "provider": "mock",
                    }
                },
            )

    def _handle_embeddings(self, payload: dict[str, Any]) -> None:
        self.server.state.before_call("embedding")
        values = payload.get("input", "")
        inputs = values if isinstance(values, list) else [values]
        if not inputs or not all(isinstance(value, str) for value in inputs):
            raise ValueError("input must be a string or string list")
        model = str(payload.get("model") or "mock-embedding")
        self._write_json(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "object": "embedding",
                        "embedding": _embedding(value),
                        "index": index,
                    }
                    for index, value in enumerate(inputs)
                ],
                "model": model,
                "usage": {
                    "prompt_tokens": sum(max(1, len(value.split())) for value in inputs),
                    "total_tokens": sum(max(1, len(value.split())) for value in inputs),
                },
            },
        )

    def _handle_chat(self, payload: dict[str, Any]) -> None:
        self.server.state.before_call("chat")
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list")
        model = str(payload.get("model") or "mock-chat")
        citation_id = _first_citation_id(messages)
        self._write_json(
            200,
            {
                "id": "mock-chat-completion",
                "object": "chat.completion",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"Mock 模型依据检索资料生成答案。[{citation_id}]",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 16, "completion_tokens": 12, "total_tokens": 28},
            },
        )

    def _handle_rerank(self, payload: dict[str, Any]) -> None:
        self.server.state.before_call("rerank")
        documents = payload.get("documents")
        if not isinstance(documents, list):
            raise ValueError("documents must be a list")
        model = str(payload.get("model") or "mock-reranker")
        self._write_json(
            200,
            {
                "id": "mock-rerank",
                "model": model,
                "results": [
                    {"index": index, "relevance_score": 1.0 - index * 0.01}
                    for index in range(len(documents))
                ],
            },
        )

    def _read_json(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length > 2 * 1024 * 1024:
            raise ValueError("request body is too large")
        raw = self.rfile.read(content_length)
        value = json.loads(raw or b"{}")
        if not isinstance(value, dict):
            raise ValueError("request body must be an object")
        return value

    def _write_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Mock-Provider", "mock")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def _embedding(value: str) -> list[float]:
    # The E2E fixture is deliberately a semantic-free Mock.  A shared unit
    # vector makes every indexed fixture retrievable by every test query while
    # still exercising the real OpenAI embedding HTTP contract and pgvector
    # storage/query path.
    del value
    return [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)


def _first_citation_id(messages: list[Any]) -> str:
    """从 RAG 注入的证据 Prompt 中回显第一个真实引用编号。"""

    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, str):
            continue
        match = re.search(r"\[(c\d+)\]", content)
        if match:
            return match.group(1)
    raise ValueError("messages must contain at least one evidence citation")


__all__ = ["EMBEDDING_DIMENSION", "MockModelServer", "MockModelState"]


if __name__ == "__main__":
    server = MockModelServer(
        (os.getenv("MOCK_HOST", "0.0.0.0"), int(os.getenv("MOCK_PORT", "9000")))
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
