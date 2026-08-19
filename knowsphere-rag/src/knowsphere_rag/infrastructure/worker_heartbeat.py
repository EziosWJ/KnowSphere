"""索引 Worker 心跳的持久化读写与安全状态转换。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

import asyncpg

from knowsphere_rag.bootstrap.config import DatabaseSettings


ConnectionFactory = Callable[..., Awaitable[Any]]


class PostgresWorkerHeartbeat:
    """把 Worker 最近一次心跳写入 RAG 数据库，供 API 进程读取。"""

    def __init__(
        self,
        database: DatabaseSettings,
        *,
        worker_name: str = "indexing",
        timeout_seconds: float = 30,
        connection_factory: ConnectionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._database = database
        self._worker_name = worker_name
        self._timeout_seconds = timeout_seconds
        self._connection_factory = connection_factory or asyncpg.connect
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    async def beat(self) -> None:
        connection = await self._connection_factory(
            self._database.asyncpg_url(),
            timeout=self._database.connect_timeout_seconds,
            command_timeout=self._database.query_timeout_seconds,
        )
        try:
            await connection.execute(
                """
                INSERT INTO rag.worker_heartbeat (worker_name, last_seen_at)
                VALUES ($1, CURRENT_TIMESTAMP)
                ON CONFLICT (worker_name)
                DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at
                """,
                self._worker_name,
            )
        finally:
            await connection.close()

    async def check(self) -> dict[str, Any]:
        try:
            connection = await self._connection_factory(
                self._database.asyncpg_url(),
                timeout=self._database.connect_timeout_seconds,
                command_timeout=self._database.query_timeout_seconds,
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError, ValueError):
            return _unavailable("WORKER_HEARTBEAT_UNAVAILABLE", "无法读取 Worker 心跳")

        try:
            try:
                last_seen = await connection.fetchval(
                    "SELECT last_seen_at FROM rag.worker_heartbeat WHERE worker_name = $1",
                    self._worker_name,
                )
            except (asyncpg.PostgresError, asyncpg.InterfaceError):
                return _unavailable("WORKER_HEARTBEAT_UNAVAILABLE", "无法读取 Worker 心跳")
        finally:
            await connection.close()

        if last_seen is None:
            return _unavailable("HEARTBEAT_MISSING", "Worker 尚未报告心跳")
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        age = max(0.0, (self._clock() - last_seen).total_seconds())
        if age > self._timeout_seconds:
            return _unavailable("HEARTBEAT_EXPIRED", "Worker 心跳已过期", age_seconds=age)
        return {"status": "available", "reason": "HEARTBEAT_FRESH", "age_seconds": age}


class InMemoryWorkerHeartbeat:
    """单元测试和本地探针使用的心跳实现，不代表跨进程生产状态。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_seen: datetime | None = None

    def beat(self) -> None:
        self._last_seen = self._clock()

    async def check(self) -> dict[str, Any]:
        if self._last_seen is None:
            return _unavailable("HEARTBEAT_MISSING", "Worker 尚未报告心跳")
        age = max(0.0, (self._clock() - self._last_seen).total_seconds())
        if age > self._timeout_seconds:
            return _unavailable("HEARTBEAT_EXPIRED", "Worker 心跳已过期", age_seconds=age)
        return {"status": "available", "reason": "HEARTBEAT_FRESH", "age_seconds": age}


def _unavailable(code: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"status": "unavailable", "reason": code, "detail": detail, **extra}
