from __future__ import annotations

import json
import threading
import unittest
from http.client import HTTPConnection

from deploy.e2e.mock_models import MockModelServer


class MockModelContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = MockModelServer(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()

    def request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        connection = HTTPConnection(self.host, self.port, timeout=2)
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = json.loads(response.read())
        connection.close()
        return response.status, result

    def test_mock_reports_identity_and_frozen_model_shapes(self) -> None:
        status, identity = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(identity["provider"], "mock")
        self.assertEqual(identity["model_contract"], "openai-compatible")

        status, embeddings = self.request(
            "POST", "/v1/embeddings", {"model": "mock-embedding", "input": ["问题", "资料"]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(embeddings["object"], "list")
        self.assertEqual(len(embeddings["data"]), 2)
        self.assertEqual(len(embeddings["data"][0]["embedding"]), 1024)
        self.assertEqual(embeddings["data"][0]["object"], "embedding")

        status, chat = self.request(
            "POST",
            "/v1/chat/completions",
            {
                "model": "mock-chat",
                "messages": [
                    {"role": "system", "content": "证据：[c7] 资料"},
                    {"role": "user", "content": "问题"},
                ],
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("[c7]", chat["choices"][0]["message"]["content"])
        self.assertEqual(chat["choices"][0]["finish_reason"], "stop")

        status, rerank = self.request(
            "POST",
            "/v1/rerank",
            {"model": "mock-reranker", "query": "问题", "documents": ["甲", "乙"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual([item["index"] for item in rerank["results"]], [0, 1])
        self.assertIn("relevance_score", rerank["results"][0])

    def test_model_error_mode_is_explicit_and_recoverable(self) -> None:
        status, mode = self.request("POST", "/__mock__/mode", {"chat": "error"})
        self.assertEqual(status, 200)
        self.assertEqual(mode["provider"], "mock")
        self.assertEqual(mode["chat"], "error")

        status, error = self.request(
            "POST",
            "/v1/chat/completions",
            {"model": "mock-chat", "messages": [{"role": "user", "content": "问题"}]},
        )
        self.assertEqual(status, 503)
        self.assertEqual(error["error"]["provider"], "mock")

        status, mode = self.request("POST", "/__mock__/mode", {})
        self.assertEqual(status, 200)
        self.assertEqual(mode["chat"], "ok")


if __name__ == "__main__":
    unittest.main()
