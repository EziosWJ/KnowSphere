"""真实 PostgreSQL 上的 Worker 心跳与过期判定。"""

from __future__ import annotations

import asyncpg

from knowsphere_rag.bootstrap.config import load_settings
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.infrastructure.worker_heartbeat import PostgresWorkerHeartbeat


async def test_worker_heartbeat_migration_write_and_expiry() -> None:
    settings = load_settings()
    worker_name = new_prefixed_ulid("worker_")
    heartbeat = PostgresWorkerHeartbeat(
        settings.database,
        worker_name=worker_name,
        timeout_seconds=30,
    )

    try:
        await heartbeat.beat()
        fresh = await heartbeat.check()
        assert fresh["status"] == "available"
        assert fresh["reason"] == "HEARTBEAT_FRESH"

        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                """
                UPDATE rag.worker_heartbeat
                SET last_seen_at = CURRENT_TIMESTAMP - INTERVAL '1 hour'
                WHERE worker_name = $1
                """,
                worker_name,
            )
        finally:
            await connection.close()

        expired = await heartbeat.check()
        assert expired["status"] == "unavailable"
        assert expired["reason"] == "HEARTBEAT_EXPIRED"
    finally:
        connection = await asyncpg.connect(settings.database.asyncpg_url())
        try:
            await connection.execute(
                "DELETE FROM rag.worker_heartbeat WHERE worker_name = $1", worker_name
            )
        finally:
            await connection.close()
