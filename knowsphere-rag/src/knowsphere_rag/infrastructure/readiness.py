"""外部依赖的只读就绪检查。"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
import httpx

from knowsphere_rag.bootstrap.config import Settings


class ReadinessChecker:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def check(self) -> tuple[bool, dict[str, Any]]:
        database_checks = await self._check_database()
        model_checks = await self._check_models()
        checks = {**database_checks, "models": model_checks}
        is_ready = all(
            check["status"] == "ok"
            for check in [checks["database"], checks["pgvector"], *model_checks.values()]
        )
        return is_ready, checks

    async def _check_database(self) -> dict[str, dict[str, str]]:
        try:
            connection = await asyncpg.connect(
                self._settings.database.asyncpg_url(),
                timeout=self._settings.database.connect_timeout_seconds,
            )
        except (asyncpg.PostgresError, OSError, asyncio.TimeoutError, ValueError) as exc:
            return {
                "database": _failed(str(exc)),
                "pgvector": _failed("数据库不可用，无法检查 vector 扩展"),
            }

        try:
            extension_version = await connection.fetchval(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
            )
        except asyncpg.PostgresError as exc:
            return {"database": _ok(), "pgvector": _failed(str(exc))}
        finally:
            await connection.close()

        if extension_version is None:
            return {"database": _ok(), "pgvector": _failed("未安装 vector 扩展")}
        return {"database": _ok(), "pgvector": _ok(version=str(extension_version))}

    async def _check_models(self) -> dict[str, dict[str, str]]:
        endpoints = {
            "embedding": self._settings.models.embedding.health_url,
            "reranker": self._settings.models.reranker.health_url,
            "chat": self._settings.models.chat.health_url,
        }
        return dict(
            zip(
                endpoints,
                await asyncio.gather(
                    *(self._check_model(name, health_url) for name, health_url in endpoints.items())
                ),
                strict=True,
            )
        )

    async def _check_model(self, name: str, health_url: str | None) -> dict[str, str]:
        if not health_url:
            return {"status": "ok", "detail": "未配置，跳过检查"}
        try:
            async with httpx.AsyncClient(timeout=self._settings.models.timeout_seconds) as client:
                response = await client.get(health_url)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            return _failed(str(exc))
        return _ok()


def _ok(**details: str) -> dict[str, str]:
    return {"status": "ok", **details}


def _failed(detail: str) -> dict[str, str]:
    return {"status": "failed", "detail": detail}

