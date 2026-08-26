"""T9 专用 RAG HTTP 故障代理。

默认只透明转发请求；通过 ``/__proxy__/mode`` 设置一次性删除响应丢失，
用来验证 Go 的 ``deleting`` 重试路径。它不是生产网关，也不参与日常 Compose。
"""

from __future__ import annotations

import json
import os
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit


class FaultProxyServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], target: str) -> None:
        self.target = urlsplit(target)
        self._lock = threading.Lock()
        self._drop_next_delete_response = False
        super().__init__(address, _FaultProxyHandler)

    def configure(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "drop_next_delete_response" in payload:
                self._drop_next_delete_response = bool(payload["drop_next_delete_response"])
            return {
                "drop_next_delete_response": self._drop_next_delete_response,
                "provider": "e2e-fault-proxy",
            }

    def consume_drop(self, method: str) -> bool:
        if method != "DELETE":
            return False
        with self._lock:
            if not self._drop_next_delete_response:
                return False
            self._drop_next_delete_response = False
            return True


class _FaultProxyHandler(BaseHTTPRequestHandler):
    server: FaultProxyServer

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/__proxy__/mode":
            self._write_json(200, self.server.configure({}))
            return
        self._forward("GET")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/__proxy__/mode":
            try:
                payload = self._read_json()
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                self._write_json(400, {"error": str(exc), "provider": "e2e-fault-proxy"})
                return
            self._write_json(200, self.server.configure(payload))
            return
        self._forward("POST")

    def do_PUT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._forward("PUT")

    def do_DELETE(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._forward("DELETE")

    def _forward(self, method: str) -> None:
        body = self._read_body()
        path = self.path if self.path.startswith("/") else f"/{self.path}"
        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in {"host", "content-length", "transfer-encoding", "connection"}
        }
        connection = HTTPConnection(self.server.target.hostname, self.server.target.port or 80, timeout=30)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            response_body = response.read()
            response_headers = {
                key: value
                for key, value in response.getheaders()
                if key.lower() not in {"connection", "transfer-encoding", "content-length"}
            }
            if self.server.consume_drop(method) and "/documents" in path:
                self.close_connection = True
                return
            self.send_response(response.status)
            for key, value in response_headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(response_body)))
            self.end_headers()
            self.wfile.write(response_body)
        except OSError as exc:
            self._write_json(
                503,
                {
                    "request_id": self.headers.get("X-Request-ID", "req_unknown"),
                    "error": {
                        "code": "RAG_PROXY_UNAVAILABLE",
                        "message": str(exc),
                        "stage": "dependency",
                        "retryable": True,
                        "details": {},
                    }
                },
            )
        finally:
            connection.close()

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks: list[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line:
                    raise ValueError("incomplete chunked request")
                size = int(line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    while self.rfile.readline().strip():
                        pass
                    break
                chunks.append(self.rfile.read(size))
                if self.rfile.read(2) != b"\r\n":
                    raise ValueError("invalid chunk terminator")
            return b"".join(chunks)
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length > 32 * 1024 * 1024:
            raise ValueError("request body is too large")
        return self.rfile.read(content_length)

    def _read_json(self) -> dict[str, Any]:
        value = json.loads(self._read_body() or b"{}")
        if not isinstance(value, dict):
            raise ValueError("request body must be an object")
        return value

    def _write_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        request_id = self.headers.get("X-Request-ID")
        if request_id:
            self.send_header("X-Request-ID", request_id)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


if __name__ == "__main__":
    server = FaultProxyServer(
        (os.getenv("RAG_PROXY_HOST", "0.0.0.0"), int(os.getenv("RAG_PROXY_PORT", "9001"))),
        os.getenv("RAG_PROXY_TARGET", "http://rag-api:8100"),
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
