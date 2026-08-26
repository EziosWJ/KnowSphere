#!/usr/bin/env python3
"""Fast, dependency-free regression tests for the deployment budget gate."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("validate-request-budget.py")
SPEC = importlib.util.spec_from_file_location("validate_request_budget", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load {SCRIPT}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class RequestBudgetValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.values = {
            "RAG_REQUEST_TIMEOUT": "10s",
            "RAG_REQUEST_BUDGET": "12s",
            "RAG_CLEANUP_MARGIN": "1s",
            "RAG_RESPONSE_MARGIN": "1s",
            "API_HTTP_WRITE_TIMEOUT": "15s",
            "RAG_REQUEST_BUDGET_SECONDS": "12",
            "RAG_REQUEST_CLEANUP_MARGIN_SECONDS": "1",
        }

    def test_validates_complete_go_and_rag_budget(self) -> None:
        self.assertEqual(MODULE.validate(self.values), [])

    def test_accepts_explicit_zero_cleanup_margin(self) -> None:
        values = {**self.values, "RAG_CLEANUP_MARGIN": "0s", "RAG_REQUEST_CLEANUP_MARGIN_SECONDS": "0"}
        self.assertEqual(MODULE.validate(values), [])

    def test_rejects_timeout_above_budget(self) -> None:
        values = {**self.values, "RAG_REQUEST_TIMEOUT": "13s"}
        self.assertIn("RAG_REQUEST_TIMEOUT 不能大于 RAG_REQUEST_BUDGET", MODULE.validate(values))

    def test_rejects_go_rag_budget_drift(self) -> None:
        values = {**self.values, "RAG_REQUEST_BUDGET_SECONDS": "11"}
        self.assertTrue(
            any("Go 与 RAG 的完整请求预算必须一致" in error for error in MODULE.validate(values))
        )


if __name__ == "__main__":
    unittest.main()
