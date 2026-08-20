#!/usr/bin/env python3
"""T10 真实模型产品闭环验收。

只通过宿主暴露的 Go 与 RAG HTTP API 验证，不导入业务模块、不直连数据库，
也不输出密钥、模型响应或夹具原文。
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


API_URL = os.getenv("REAL_MODELS_API_URL", "http://127.0.0.1:18082").rstrip("/")
RAG_URL = os.getenv("REAL_MODELS_RAG_URL", "http://127.0.0.1:18102").rstrip("/")
RAG_API_KEY = os.environ.get("RAG_INTERNAL_API_KEY", "")
PROFILE_ID = "profile_01J5P1D5RAGDEFAULT0000000"
PROFILE_VERSION = 1
ROOT_DIR = Path(__file__).resolve().parents[2]
FIXTURES = (
    (
        ROOT_DIR / "knowsphere-rag/tests/fixtures/industries/veterans-service/service-guide.md",
        "退役相关事项办理要准备什么材料？",
    ),
    (
        ROOT_DIR / "knowsphere-rag/tests/fixtures/industries/real-estate-service/registration-guide.md",
        "不动产登记需要准备哪些材料？",
    ),
)

T = TypeVar("T")


def http_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: Any | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        request_headers.setdefault("Content-Type", "application/json")
    request = Request(f"{base_url}{path}", data=body, headers=request_headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, _decode(response.read()), dict(response.headers.items())
    except HTTPError as error:
        return error.code, _decode(error.read()), dict(error.headers.items())
    except URLError as error:
        raise AssertionError(f"HTTP {method} {base_url}{path} unavailable") from error


def http_multipart(
    path: str,
    *,
    token: str,
    file_path: Path,
    request_id: str,
) -> tuple[int, dict[str, Any]]:
    boundary = f"----knowsphere-t10-{uuid.uuid4().hex}"
    content = file_path.read_bytes()
    parts = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\n\r\n"
        f"{json.dumps({'source': 't10-real-models'}, ensure_ascii=False)}\r\n".encode(),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_path.name}\"\r\n"
            "Content-Type: text/markdown\r\n\r\n"
        ).encode()
        + content
        + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    )
    body = b"".join(parts)
    request = Request(
        f"{API_URL}{path}",
        data=body,
        headers={
            "Accept": "application/json",
            "Authorization": token,
            "Idempotency-Key": f"t10-{uuid.uuid4().hex}",
            "X-Request-ID": request_id,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, _decode(response.read())
    except HTTPError as error:
        return error.code, _decode(error.read())


def _decode(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise AssertionError("response is not JSON") from error
    if not isinstance(value, dict):
        raise AssertionError("response must be a JSON object")
    return value


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def wait_for(label: str, predicate: Callable[[], T | None], *, timeout: float = 90) -> T:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value is not None:
                return value
        except (AssertionError, HTTPError, URLError) as error:
            last_error = error
        time.sleep(0.5)
    suffix = f": {last_error}" if last_error else ""
    raise AssertionError(f"timeout waiting for {label}{suffix}")


def rag_headers(request_id: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": RAG_API_KEY}
    if request_id:
        headers["X-Request-ID"] = request_id
    return headers


def login() -> str:
    status, payload, _ = http_json(
        API_URL,
        "/api/auth/login",
        method="POST",
        payload={"username": "admin", "password": "admin123"},
    )
    token = payload.get("data", {}).get("tokenValue")
    expect(
        status == 200 and isinstance(token, str) and token.startswith("Bearer "),
        "administrator login failed",
    )
    return token


def create_kb(token: str) -> str:
    status, payload, _ = http_json(
        API_URL,
        "/api/v1/knowledge-bases",
        method="POST",
        payload={
            "name": f"T10 真实模型验收 {uuid.uuid4().hex[:10]}",
            "description": "isolated T10 real-model product closure",
            "ragProfileId": PROFILE_ID,
            "ragProfileVersion": PROFILE_VERSION,
        },
        headers={"Authorization": token, "X-Request-ID": f"t10-create-{uuid.uuid4().hex}"},
    )
    value = payload.get("data")
    kb_id = value.get("knowledgeBaseId") if isinstance(value, dict) else None
    expect(
        status == 201 and isinstance(kb_id, str) and kb_id.startswith("kb_"),
        "knowledge-base creation failed",
    )
    return kb_id


def document_state(token: str, kb_id: str, document_id: str) -> dict[str, Any]:
    status, payload, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(document_id, safe='')}",
        headers={"Authorization": token},
    )
    value = payload.get("data")
    expect(status == 200 and isinstance(value, dict), "document status query failed")
    return value


def wait_for_index(token: str, kb_id: str, document_id: str) -> dict[str, Any]:
    def indexed() -> dict[str, Any] | None:
        state = document_state(token, kb_id, document_id)
        if state.get("indexStatus") == "succeeded":
            return state
        return None

    state = wait_for("document indexing", indexed)
    expect(int(state.get("ragChunkCount", 0)) > 0, "indexed document has no chunks")
    return state


def ask(token: str, kb_id: str, query: str, request_id: str, document_id: str) -> None:
    status, payload, headers = http_json(
        API_URL,
        "/api/v1/knowledge-bases/chat",
        method="POST",
        payload={"query": query, "knowledgeBaseIds": [kb_id]},
        headers={"Authorization": token, "X-Request-ID": request_id},
        timeout=90,
    )
    result = payload.get("data")
    expect(status == 200 and isinstance(result, dict), "non-streaming product chat failed")
    expect(result.get("requestId") == request_id, "request ID was not propagated through Go and RAG")
    expect(headers.get("X-Request-Id") == request_id, "response request ID is missing")
    expect(result.get("status") == "answered", "real-model answer did not pass evidence gate")
    expect(
        isinstance(result.get("answer"), str) and bool(result["answer"].strip()),
        "real-model answer is empty",
    )
    expect(result.get("degraded") is False, "reranker did not participate successfully")
    citations = result.get("citations")
    expect(
        isinstance(citations, list)
        and any(
            item.get("documentId") == document_id
            for item in citations
            if isinstance(item, dict)
        ),
        "answer lacks a trusted citation for the uploaded document",
    )


def delete_resources(token: str, kb_id: str, document_id: str) -> None:
    document_route = f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(document_id, safe='')}"
    status, _, _ = http_json(
        API_URL,
        document_route,
        method="DELETE",
        headers={"Authorization": token, "X-Request-ID": f"t10-delete-doc-{uuid.uuid4().hex}"},
    )
    expect(status == 204, "document deletion failed")
    status, _, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}",
        method="DELETE",
        headers={"Authorization": token, "X-Request-ID": f"t10-delete-kb-{uuid.uuid4().hex}"},
    )
    expect(status == 204, "knowledge-base deletion failed")


def verify_capabilities() -> None:
    def capabilities_ready() -> dict[str, Any] | None:
        status, payload, _ = http_json(RAG_URL, "/v1/capabilities", headers=rag_headers())
        capabilities = payload.get("capabilities")
        if status != 200 or not isinstance(capabilities, dict):
            return None
        required = ("indexing", "question_answering", "worker", "reranker")
        if all(
            isinstance(capabilities.get(name), dict)
            and capabilities[name].get("status") == "available"
            for name in required
        ):
            return capabilities
        return None

    wait_for("three-model capability check", capabilities_ready)


def run_fixture(token: str, fixture: Path, query: str) -> None:
    kb_id = create_kb(token)
    request_id = f"t10-upload-{uuid.uuid4().hex}"
    status, payload = http_multipart(
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents",
        token=token,
        file_path=fixture,
        request_id=request_id,
    )
    value = payload.get("data")
    document_id = value.get("documentId") if isinstance(value, dict) else None
    expect(
        status == 201 and isinstance(document_id, str) and document_id.startswith("doc_"),
        "document upload failed",
    )
    wait_for_index(token, kb_id, document_id)
    ask(token, kb_id, query, f"t10-chat-{uuid.uuid4().hex}", document_id)
    delete_resources(token, kb_id, document_id)
    print(
        "T10 fixture: index=succeeded chunks>0 answer=nonempty "
        "reranker=active citation=trusted request_id=propagated cleanup=complete"
    )


def main() -> None:
    expect(RAG_API_KEY, "RAG_INTERNAL_API_KEY must be available to the controlled check")
    for fixture, _ in FIXTURES:
        expect(fixture.is_file(), "required public fixture is missing")
    verify_capabilities()
    token = login()
    for fixture, query in FIXTURES:
        run_fixture(token, fixture, query)
    print("T10 real-model product closure: PASS")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"T10 real-model product closure: FAIL: {error}", file=sys.stderr)
        raise SystemExit(1)
