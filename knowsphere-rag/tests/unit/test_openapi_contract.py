from __future__ import annotations

import json
from pathlib import Path

from knowsphere_rag.main import create_app


def test_committed_openapi_matches_runtime_contract() -> None:
    path = Path(__file__).parents[2] / "docs" / "openapi.json"
    committed = json.loads(path.read_text(encoding="utf-8"))
    assert committed == create_app().openapi()


def test_status_contract_documents_request_id_and_stable_errors() -> None:
    contract = create_app().openapi()
    components = contract["components"]["schemas"]
    execution_states = ["queued", "running", "succeeded", "failed"]
    for schema_name in ("DocumentResponse", "IndexVersionResponse", "IndexJobResponse"):
        assert components[schema_name]["properties"]["status"]["enum"] == execution_states
    assert components["ApiErrorBody"]["properties"]["retryable"]["type"] == "boolean"
    for path in (
        "/v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}",
        "/v1/index-jobs/{job_id}",
    ):
        operation = contract["paths"][path]["get"]
        assert "X-Request-ID" in operation["responses"]["200"]["headers"]
        for status_code in ("401", "404"):
            schema = operation["responses"][status_code]["content"]["application/json"]["schema"]
            assert schema["$ref"] == "#/components/schemas/ApiErrorEnvelope"

    reindex = contract["paths"]["/v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}/reindex"]["post"]
    assert "Idempotency-Key" in {parameter["name"] for parameter in reindex["parameters"]}
    assert "X-Request-ID" in {parameter["name"] for parameter in reindex["parameters"]}
    assert "409" in reindex["responses"]
    delete = contract["paths"]["/v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}"]["delete"]
    assert "Idempotency-Key" in {parameter["name"] for parameter in delete["parameters"]}
    assert "X-Request-ID" in {parameter["name"] for parameter in delete["parameters"]}


def test_chat_contract_documents_request_id_and_stable_error_responses() -> None:
    operation = create_app().openapi()["paths"]["/v1/chat"]["post"]
    assert operation["responses"]["200"]["headers"]["X-Request-ID"]["schema"] == {"type": "string"}
    for status_code in ("401", "422", "503"):
        response = operation["responses"][status_code]
        assert response["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/ApiErrorEnvelope"
        assert "X-Request-ID" in response["headers"]
