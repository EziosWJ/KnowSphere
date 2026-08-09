"""隔离 pgvector 集成测试的运行时保护。"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from knowsphere_rag.bootstrap.config import load_settings


_RUN_FLAG = "RUN_RAG_INTEGRATION_TESTS"
_EXPECTED_HOST = "127.0.0.1"
_EXPECTED_PORT = 15432
_EXPECTED_DATABASE = "knowsphere_test"
_INTEGRATION_ROOT = Path(__file__).parent


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    integration_items = [
        item for item in items if Path(str(item.path)).is_relative_to(_INTEGRATION_ROOT)
    ]
    if not integration_items:
        return

    if os.getenv(_RUN_FLAG) != "1":
        skip = pytest.mark.skip(reason=f"仅在显式指定 {_RUN_FLAG}=1 时运行隔离 pgvector 测试")
        for item in integration_items:
            item.add_marker(skip)
        return

    settings = load_settings()
    endpoint = urlsplit(settings.database.asyncpg_url())
    if (
        endpoint.hostname != _EXPECTED_HOST
        or endpoint.port != _EXPECTED_PORT
        or endpoint.path.lstrip("/") != _EXPECTED_DATABASE
    ):
        raise pytest.UsageError(
            "RAG 集成测试只允许连接 127.0.0.1:15432/knowsphere_test；"
            "请使用 make rag-integration。"
        )
