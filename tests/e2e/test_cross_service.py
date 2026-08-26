#!/usr/bin/env python3
"""T9 最高层真实 HTTP 验收。

脚本只访问宿主暴露的 Go、RAG、Mock 和故障代理端口；Go 与 RAG 之间的调用
由 Compose 网络完成。它不导入任何业务模块，也不连接测试数据库。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


API_URL = os.getenv("E2E_API_URL", "http://127.0.0.1:18081").rstrip("/")
RAG_URL = os.getenv("E2E_RAG_URL", "http://127.0.0.1:18101").rstrip("/")
MOCK_URL = os.getenv("E2E_MOCK_URL", "http://127.0.0.1:19090").rstrip("/")
PROXY_URL = os.getenv("E2E_PROXY_URL", "http://127.0.0.1:19091").rstrip("/")
RAG_API_KEY = os.environ.get("RAG_INTERNAL_API_KEY", "")
PROFILE_ID = "profile_01J5P1D5RAGDEFAULT0000000"
PROFILE_VERSION = 1
INCOMPATIBLE_KB_ID = "kb_t9_incompatible_profile"
COMPOSE_PROJECT = os.getenv("E2E_COMPOSE_PROJECT", "knowsphere-e2e")
COMPOSE_FILE = os.getenv("E2E_COMPOSE_FILE", "deploy/compose.e2e.yaml")
COMPOSE_ENV_FILES = [
    value
    for value in os.getenv("E2E_COMPOSE_ENV_FILES", "deploy/.env.local,deploy/env/e2e.env").split(",")
    if value
]
FIXTURE = Path(__file__).with_name("fixtures").joinpath("knowledge.md")


def http_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: Any | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10,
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
        raise AssertionError(f"HTTP {method} {base_url}{path} unavailable: {error}") from error


def http_multipart(
    base_url: str,
    path: str,
    *,
    file_path: Path,
    filename: str,
    media_type: str,
    headers: dict[str, str],
    metadata: dict[str, Any],
) -> tuple[int, dict[str, Any], dict[str, str]]:
    boundary = f"----knowsphere-t9-{uuid.uuid4().hex}"
    content = file_path.read_bytes()
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\n\r\n"
        f"{json.dumps(metadata, ensure_ascii=False)}\r\n".encode(),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {media_type}\r\n\r\n"
        ).encode()
        + content
        + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    request_headers = {
        "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(sum(len(part) for part in parts)),
        **headers,
    }
    request = Request(
        f"{base_url}{path}",
        data=b"".join(parts),
        headers=request_headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, _decode(response.read()), dict(response.headers.items())
    except HTTPError as error:
        return error.code, _decode(error.read()), dict(error.headers.items())


def _decode(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise AssertionError(f"response is not JSON: {raw[:200]!r}") from error
    if not isinstance(value, dict):
        raise AssertionError(f"response must be an object: {value!r}")
    return value


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def wait_for(label: str, predicate, *, timeout: float = 30, interval: float = 0.25):
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (AssertionError, HTTPError, URLError) as error:
            last_error = error
        time.sleep(interval)
    detail = f": {last_error}" if last_error else ""
    raise AssertionError(f"timeout waiting for {label}{detail}")


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    command = ["docker", "compose", "--project-name", COMPOSE_PROJECT]
    for env_file in COMPOSE_ENV_FILES:
        command.extend(["--env-file", env_file])
    command.extend(["-f", COMPOSE_FILE, *args])
    return subprocess.run(command, check=check, text=True, capture_output=True)


def model_mode(**values: Any) -> dict[str, Any]:
    status, payload, _ = http_json(MOCK_URL, "/__mock__/mode", method="POST", payload=values)
    expect(status == 200, f"Mock mode update failed: {status} {payload}")
    return payload


def proxy_mode(**values: Any) -> dict[str, Any]:
    status, payload, _ = http_json(PROXY_URL, "/__proxy__/mode", method="POST", payload=values)
    expect(status == 200, f"proxy mode update failed: {status} {payload}")
    return payload


def rag_headers(request_id: str | None = None) -> dict[str, str]:
    result = {"X-API-Key": RAG_API_KEY}
    if request_id:
        result["X-Request-ID"] = request_id
    return result


def create_kb(token: str, *, name: str) -> dict[str, Any]:
    status, payload, _ = http_json(
        API_URL,
        "/api/v1/knowledge-bases",
        method="POST",
        payload={
            "name": name,
            "description": "T9 real HTTP Mock acceptance",
        },
        headers={"Authorization": token, "X-Request-ID": f"t9-create-{uuid.uuid4().hex}"},
    )
    expect(status == 201, f"create KB failed: {status} {payload}")
    value = payload.get("data")
    expect(isinstance(value, dict), f"create KB data missing: {payload}")
    expect(str(value.get("knowledgeBaseId", "")).startswith("kb_"), f"invalid kb ID: {value}")
    return value


def upload(
    token: str,
    kb_id: str,
    idempotency_key: str,
    *,
    request_id: str | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {
        "Authorization": token,
        "Idempotency-Key": idempotency_key,
        "X-Request-ID": request_id or f"t9-upload-{uuid.uuid4().hex}",
    }
    status, payload, _ = http_multipart(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents",
        file_path=FIXTURE,
        filename=FIXTURE.name,
        media_type="text/markdown",
        headers=headers,
        metadata={"source": "t9-e2e", "provider": "mock"},
    )
    return status, payload


def document_state(token: str, kb_id: str, doc_id: str) -> dict[str, Any]:
    status, payload, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(doc_id, safe='')}",
        headers={"Authorization": token},
    )
    expect(status == 200, f"get document failed: {status} {payload}")
    return payload["data"]


def refresh_document_state(token: str, kb_id: str, doc_id: str) -> dict[str, Any]:
    status, payload, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(doc_id, safe='')}/sync/refresh",
        method="POST",
        headers={"Authorization": token, "X-Request-ID": f"t9-refresh-{uuid.uuid4().hex}"},
    )
    expect(status == 200, f"refresh document failed: {status} {payload}")
    value = payload.get("data")
    expect(isinstance(value, dict), f"refresh document data missing: {payload}")
    return value


def assert_audit(token: str, *operation_types: str) -> None:
    status, payload, _ = http_json(
        API_URL,
        "/api/system/oper-log/page?page=1&pageSize=100",
        headers={"Authorization": token},
    )
    expect(status == 200, f"read operation audit failed: {status} {payload}")
    records = payload.get("data", {}).get("records", [])
    found = {record.get("operationType") for record in records if isinstance(record, dict)}
    missing = [value for value in operation_types if value not in found]
    expect(not missing, f"operation audit missing {missing}; found {sorted(found)}")


def poll_index(
    token: str,
    kb_id: str,
    doc_id: str,
    job_id: str,
    *,
    initial_product_states: set[str] | None = None,
    initial_execution_states: set[str] | None = None,
) -> tuple[dict[str, Any], set[str], set[str]]:
    product_states: set[str] = {"pending", *(initial_product_states or set())}
    execution_states: set[str] = set(initial_execution_states or set())

    def check() -> bool:
        # Explicitly refresh the product projection every poll. This keeps the
        # observed queued -> running -> succeeded path owned by the E2E command
        # rather than by the background reconciler's scheduling interval.
        state = refresh_document_state(token, kb_id, doc_id)
        product_states.add(str(state.get("indexStatus")))
        status, payload, _ = http_json(
            RAG_URL,
            f"/v1/index-jobs/{quote(job_id, safe='')}",
            headers=rag_headers(),
        )
        expect(status == 200, f"get RAG job failed: {status} {payload}")
        execution_states.add(str(payload.get("status")))
        return state if state.get("indexStatus") == "succeeded" else None

    value = wait_for("document index succeeded", check, timeout=45, interval=0.2)
    expect({"pending", "queued", "running", "succeeded"}.issubset(product_states), f"state path incomplete: {product_states}")
    expect({"queued", "running", "succeeded"}.issubset(execution_states), f"execution path incomplete: {execution_states}")
    return value, product_states, execution_states


def wait_rag_ready() -> None:
    wait_for(
        "RAG readiness",
        lambda: http_json(RAG_URL, "/ready", headers=rag_headers())[0] == 200,
        timeout=60,
        interval=0.5,
    )
    status, payload, _ = http_json(RAG_URL, "/ready", headers=rag_headers())
    expect(status == 200 and payload.get("status") == "ready", f"RAG not ready: {status} {payload}")


def main() -> None:
    expect(RAG_API_KEY, "RAG_INTERNAL_API_KEY must be exported for E2E")
    expect(FIXTURE.exists(), f"missing E2E fixture: {FIXTURE}")
    status, identity, _ = http_json(MOCK_URL, "/health")
    expect(status == 200, f"Mock health failed: {status} {identity}")
    expect(identity.get("provider") == "mock", f"model provider is not explicitly Mock: {identity}")
    expect(identity.get("model_contract") == "openai-compatible", f"model contract missing: {identity}")
    wait_rag_ready()
    status, capabilities, _ = http_json(RAG_URL, "/v1/capabilities", headers=rag_headers())
    expect(status == 200, f"RAG capabilities failed: {status} {capabilities}")
    expect(capabilities["capabilities"]["indexing"]["status"] == "available", f"indexing unavailable: {capabilities}")

    status, login, _ = http_json(
        API_URL,
        "/api/auth/login",
        method="POST",
        payload={"username": "admin", "password": "admin123"},
    )
    expect(status == 200, f"login failed: {status} {login}")
    token = login.get("data", {}).get("tokenValue")
    expect(isinstance(token, str) and token.startswith("Bearer "), f"login token missing: {login}")

    kb = create_kb(token, name=f"T9 主链 {uuid.uuid4().hex[:10]}")
    kb_id = str(kb["knowledgeBaseId"])
    status, rag_kb, _ = http_json(RAG_URL, f"/v1/knowledge-bases/{quote(kb_id, safe='')}", headers=rag_headers())
    expect(status == 200 and rag_kb.get("knowledge_base_id") == kb_id, f"kb identity diverged: {rag_kb}")
    expect(kb.get("ragProfileId") == PROFILE_ID, f"create did not use the service default profile: {kb}")
    expect(kb.get("ragProfileVersion") == PROFILE_VERSION, f"create profile version diverged: {kb}")

    # Ordinary metadata editing may clear description, but it must preserve the
    # service-owned RAG profile and must not smuggle a profile switch through PUT.
    original_profile = (kb.get("ragProfileId"), kb.get("ragProfileVersion"))
    update_status, updated, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}",
        method="PUT",
        payload={"name": kb["name"], "description": None},
        headers={"Authorization": token, "X-Request-ID": f"t9-update-{uuid.uuid4().hex}"},
    )
    updated_data = updated.get("data") or {}
    expect(update_status == 200, f"ordinary KB update failed: {update_status} {updated}")
    expect(updated_data.get("description") is None, f"ordinary update did not clear description: {updated}")
    expect(
        (updated_data.get("ragProfileId"), updated_data.get("ragProfileVersion")) == original_profile,
        f"ordinary update changed RAG profile: {updated}",
    )
    status, rag_kb, _ = http_json(RAG_URL, f"/v1/knowledge-bases/{quote(kb_id, safe='')}", headers=rag_headers())
    expect(
        status == 200
        and rag_kb.get("description") is None
        and rag_kb.get("default_rag_profile") == {"profile_id": PROFILE_ID, "version": PROFILE_VERSION},
        f"RAG ordinary update projection drifted: {rag_kb}",
    )

    # RAG outage before acceptance leaves a Go-owned pending document; retry uses
    # the same product ID and idempotency key after the service recovers.
    compose("stop", "rag-api")
    outage_key = f"t9-outage-{uuid.uuid4().hex}"
    outage_request_id = f"t9-outage-upload-{uuid.uuid4().hex}"
    failed_status, failed_upload = upload(token, kb_id, outage_key, request_id=outage_request_id)
    expect(failed_status == 502, f"RAG outage did not preserve dependency error: {failed_status} {failed_upload}")
    error_detail = failed_upload.get("data") or {}
    expect(error_detail.get("code") == "RAG_PROXY_UNAVAILABLE", f"proxy error code drifted: {failed_upload}")
    expect(error_detail.get("stage") == "dependency", f"proxy error stage drifted: {failed_upload}")
    expect(error_detail.get("retryable") is True, f"proxy outage must be retryable: {failed_upload}")
    expect(error_detail.get("requestId") == outage_request_id, f"proxy request ID was not preserved: {failed_upload}")
    pending = error_detail.get("document") or {}
    doc_id = str(pending.get("documentId", ""))
    expect(doc_id.startswith("doc_") and pending.get("indexStatus") == "pending", f"pending projection missing: {pending}")
    # Keep the durable job queued while the RAG API recovers; this makes the
    # externally visible queued transition deterministic instead of a timing
    # accident between reconciliation and the test poller.
    compose("stop", "rag-worker")
    compose("start", "rag-api")
    wait_rag_ready()
    # Hold the real worker in the model call long enough for the external
    # poller to observe both queued and running, rather than depending on
    # scheduler timing on a loaded CI host.
    model_mode(embedding_delay_seconds=1.5)
    retry_status, retried, _ = http_json(
        API_URL,
        f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(doc_id, safe='')}/sync/retry",
        method="POST",
        headers={"Authorization": token, "X-Request-ID": f"t9-retry-{uuid.uuid4().hex}"},
    )
    expect(retry_status == 200, f"pending retry failed: {retry_status} {retried}")
    expect(retried.get("data", {}).get("documentId") == doc_id, f"retry changed document identity: {retried}")
    queued = document_state(token, kb_id, doc_id)
    expect(queued.get("indexStatus") == "queued", f"queued projection missing: {queued}")
    job_id = str(retried.get("data", {}).get("ragJobId", ""))
    expect(job_id.startswith("job_"), f"retry job identity missing: {retried}")
    queued_job_status, queued_job, _ = http_json(
        RAG_URL,
        f"/v1/index-jobs/{quote(job_id, safe='')}",
        headers=rag_headers(),
    )
    expect(queued_job_status == 200 and queued_job.get("status") == "queued", f"queued execution missing: {queued_job}")
    compose("start", "rag-worker")

    duplicate_status, duplicate = upload(token, kb_id, outage_key)
    expect(duplicate_status in (200, 201), f"idempotent upload failed: {duplicate_status} {duplicate}")
    expect(duplicate.get("data", {}).get("documentId") == doc_id, f"upload retry changed identity: {duplicate}")
    accepted = document_state(token, kb_id, doc_id)
    job_id = str(accepted.get("ragJobId", ""))
    expect(job_id.startswith("job_"), f"job identity missing: {accepted}")
    final_state, _, _ = poll_index(
        token,
        kb_id,
        doc_id,
        job_id,
        initial_product_states={"queued"},
        initial_execution_states={"queued"},
    )
    expect(final_state.get("ragChunkCount", 0) > 0, f"index chunk count missing: {final_state}")

    # Model errors are visible at the real RAG boundary and recover without a
    # fake answer; non-streaming trial calls are not retried by Go.
    model_mode(chat="error")
    status, model_error, _ = http_json(
        API_URL,
        "/api/v1/knowledge-bases/chat",
        method="POST",
        payload={"query": "测试模型错误", "knowledgeBaseIds": [kb_id]},
        headers={"Authorization": token, "X-Request-ID": "t9-model-error"},
    )
    # RAG exposes MODEL_UNAVAILABLE as 503; the Go platform deliberately
    # maps downstream model failures to its stable dependency 502 envelope.
    expect(status in (502, 503), f"model error was not surfaced: {status} {model_error}")
    detail = model_error.get("data") or {}
    expect(detail.get("code") == "MODEL_UNAVAILABLE", f"model error code missing: {model_error}")
    model_mode()

    request_id = f"t9-trial-{uuid.uuid4().hex}"
    status, trial, trial_headers = http_json(
        API_URL,
        "/api/v1/knowledge-bases/chat",
        method="POST",
        payload={"query": "如何验证跨服务索引？", "knowledgeBaseIds": [kb_id]},
        headers={"Authorization": token, "X-Request-ID": request_id},
    )
    expect(status == 200, f"trial failed: {status} {trial}")
    result = trial.get("data", {})
    expect(result.get("requestId") == request_id, f"request ID not propagated: {trial}")
    expect(result.get("citations") and result["citations"][0].get("documentId") == doc_id, f"citation not trusted: {trial}")
    expect(trial_headers.get("X-Request-Id") == request_id, f"response request ID missing: {trial_headers}")

    # The Compose seed owns this second product/RAG projection. It intentionally
    # uses a different profile so the trial boundary proves the all-or-nothing
    # joint-search rejection without weakening the ordinary create contract.
    status, rejected, _ = http_json(
        API_URL,
        "/api/v1/knowledge-bases/chat",
        method="POST",
        payload={"query": "联合试问", "knowledgeBaseIds": [kb_id, INCOMPATIBLE_KB_ID]},
        headers={"Authorization": token, "X-Request-ID": "t9-incompatible"},
    )
    expect(status == 422, f"incompatible joint trial accepted: {status} {rejected}")
    expect(
        rejected.get("data", {}).get("problemIds") == [kb_id, INCOMPATIBLE_KB_ID],
        f"joint rejection lacks stable problem IDs: {rejected}",
    )

    # Lease recovery: stop the only Worker after it owns a running job, let the
    # durable lease expire, then start the same Worker and observe attempts=2.
    # Use a separate KB because the product correctly rejects duplicate content
    # submissions within one KB, even when their idempotency keys differ.
    lease_kb = create_kb(token, name=f"T9 租约 {uuid.uuid4().hex[:10]}")
    lease_kb_id = str(lease_kb["knowledgeBaseId"])
    model_mode(embedding_delay_seconds=8)
    lease_status, lease_upload = upload(token, lease_kb_id, f"t9-lease-{uuid.uuid4().hex}")
    expect(lease_status in (200, 201), f"lease fixture upload failed: {lease_status} {lease_upload}")
    lease_doc = lease_upload["data"]["documentId"]
    lease_job = lease_upload["data"]["ragJobId"]
    wait_for(
        "lease job running",
        lambda: _job_is(lease_job, "running"),
        timeout=20,
        interval=0.2,
    )
    compose("stop", "rag-worker")
    model_mode(embedding_delay_seconds=0.1)
    time.sleep(4)
    compose("start", "rag-worker")
    wait_for("lease job reclaimed", lambda: _job_attempts(lease_job) >= 2, timeout=30, interval=0.3)
    wait_for(
        "reclaimed document succeeded",
        lambda: document_state(token, lease_kb_id, lease_doc).get("indexStatus") == "succeeded",
        timeout=45,
        interval=0.3,
    )

    # T7 supplies the product deletion routes. Keep the probe explicit so a
    # stale parent worktree fails loudly instead of claiming deletion coverage.
    deletion_routes = [
        f"/api/v1/knowledge-bases/{quote(lease_doc, safe='')}",
        f"/api/v1/knowledge-bases/{quote(lease_kb_id, safe='')}/documents/{quote(lease_doc, safe='')}",
    ]
    deletion_route = _first_supported_delete_route(token, deletion_routes)
    expect(deletion_route is not None, "T7 deletion route is not present; cannot claim deletion E2E")
    _run_deletion_flow(token, lease_kb_id, lease_doc, deletion_route)
    assert_audit(token, "knowledge_base.create", "knowledge_document.upload")
    print("T9 cross-service E2E: PASS (Mock provider, real HTTP, isolated pgvector)")


def _job_is(job_id: str, expected: str) -> bool:
    status, payload, _ = http_json(RAG_URL, f"/v1/index-jobs/{quote(job_id, safe='')}", headers=rag_headers())
    return status == 200 and payload.get("status") == expected


def _job_attempts(job_id: str) -> int:
    status, payload, _ = http_json(RAG_URL, f"/v1/index-jobs/{quote(job_id, safe='')}", headers=rag_headers())
    return int(payload.get("attempts", 0)) if status == 200 else 0


def _first_supported_delete_route(token: str, routes: list[str]) -> str | None:
    for route in routes:
        status, payload, _ = http_json(API_URL, route, headers={"Authorization": token})
        if status == 200 and payload.get("data"):
            return route
    return None


def _run_deletion_flow(token: str, kb_id: str, doc_id: str, route: str) -> None:
    if "/documents/" not in route:
        raise AssertionError("document deletion route must include the document resource")
    kb_route = f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}"
    status, conflict, _ = http_json(API_URL, kb_route, method="DELETE", headers={"Authorization": token})
    expect(status == 409, f"non-empty KB deletion was not rejected: {status} {conflict}")
    # The first DELETE above intentionally probes and may have entered deleting;
    # retrying the same stable ID must be safe and eventually report deleted.
    proxy_mode(drop_next_delete_response=True)
    status, payload, _ = http_json(API_URL, route, method="DELETE", headers={"Authorization": token})
    expect(status in (200, 202, 502, 504), f"delete response-loss path unexpected: {status} {payload}")
    wait_for(
        "document deleted after lost response",
        lambda: _delete_and_check(token, kb_id, route, doc_id),
        timeout=30,
        interval=0.5,
    )
    status, conflict, _ = http_json(API_URL, kb_route, method="DELETE", headers={"Authorization": token})
    expect(status in (200, 204), f"empty KB delete failed: {status} {conflict}")


def _delete_and_check(token: str, kb_id: str, route: str, doc_id: str) -> bool:
    status, payload, _ = http_json(API_URL, route, method="DELETE", headers={"Authorization": token})
    if status not in (200, 202, 204):
        return False
    if status == 204:
        return True
    value = payload.get("data") or {}
    if value.get("status") == "deleted" or (
        value.get("documentId") == doc_id and value.get("lifecycleStatus") == "deleted"
    ):
        return True
    rag_status, _, _ = http_json(
        RAG_URL,
        f"/v1/knowledge-bases/{quote(kb_id, safe='')}/documents/{quote(doc_id, safe='')}",
        headers=rag_headers(),
    )
    return rag_status == 404


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"T9 cross-service E2E: FAIL: {error}", file=sys.stderr)
        sys.exit(1)
