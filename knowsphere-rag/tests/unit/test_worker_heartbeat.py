from __future__ import annotations

from datetime import datetime, timedelta, timezone

from knowsphere_rag.infrastructure.worker_heartbeat import InMemoryWorkerHeartbeat


async def test_worker_heartbeat_transitions_from_fresh_to_expired_without_exposing_details(
) -> None:
    now = [datetime(2026, 8, 18, tzinfo=timezone.utc)]
    heartbeat = InMemoryWorkerHeartbeat(timeout_seconds=30, clock=lambda: now[0])

    heartbeat.beat()
    fresh = await heartbeat.check()
    now[0] += timedelta(seconds=31)
    expired = await heartbeat.check()

    assert fresh["status"] == "available"
    assert fresh["reason"] == "HEARTBEAT_FRESH"
    assert expired["status"] == "unavailable"
    assert expired["reason"] == "HEARTBEAT_EXPIRED"
    assert "api_key" not in repr(expired)
    assert "base_url" not in repr(expired)
