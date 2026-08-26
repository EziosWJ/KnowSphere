"""跨服务试问请求预算与阶段上限。"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

from starlette.datastructures import Headers


REQUEST_DEADLINE_HEADER = "X-Request-Deadline"
REQUEST_TIMEOUT_HEADER = "X-Request-Timeout-Ms"


class RequestBudgetExceeded(TimeoutError):
    """完整请求预算或保留余量已耗尽。"""

    def __init__(self, stage: str) -> None:
        super().__init__(f"{stage} 阶段没有剩余请求预算")
        self.stage = stage


@dataclass(frozen=True)
class RequestBudget:
    """以单调时钟表示的完整请求截止时间。"""

    deadline: float
    cleanup_margin_seconds: float

    @classmethod
    def from_headers(
        cls,
        headers: Headers,
        *,
        configured_budget_seconds: float,
        cleanup_margin_seconds: float,
    ) -> "RequestBudget":
        now_monotonic = time.monotonic()
        configured_deadline = now_monotonic + configured_budget_seconds
        incoming_deadline = _incoming_deadline(headers, now_monotonic)
        deadline = min(configured_deadline, incoming_deadline) if incoming_deadline else configured_deadline
        return cls(deadline=deadline, cleanup_margin_seconds=cleanup_margin_seconds)

    @classmethod
    def local(
        cls, *, configured_budget_seconds: float, cleanup_margin_seconds: float
    ) -> "RequestBudget":
        return cls(
            deadline=time.monotonic() + configured_budget_seconds,
            cleanup_margin_seconds=cleanup_margin_seconds,
        )

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def stage_timeout(self, stage: str, cap_seconds: float) -> float:
        """返回阶段上限与剩余预算（扣除清理余量）中的较小值。"""

        available = self.remaining_seconds() - self.cleanup_margin_seconds
        if available <= 0:
            raise RequestBudgetExceeded(stage)
        return min(cap_seconds, available)


def _incoming_deadline(headers: Headers, now_monotonic: float) -> float | None:
    raw_deadline = headers.get(REQUEST_DEADLINE_HEADER)
    if raw_deadline:
        parsed = _parse_deadline(raw_deadline)
        if parsed is not None:
            return now_monotonic + (parsed - time.time())

    raw_timeout = headers.get(REQUEST_TIMEOUT_HEADER)
    if raw_timeout:
        try:
            timeout_ms = int(raw_timeout)
        except ValueError:
            return None
        if timeout_ms >= 0:
            return now_monotonic + timeout_ms / 1_000
    return None


def _parse_deadline(value: str) -> float | None:
    try:
        if value.isdigit():
            return int(value) / 1_000
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        return datetime.fromisoformat(normalized).timestamp()
    except (TypeError, ValueError, OverflowError):
        try:
            return parsedate_to_datetime(value).timestamp()
        except (TypeError, ValueError, OverflowError):
            return None


def timeout_milliseconds(seconds: float) -> int:
    """将阶段预算编码为至少 1ms 的整数，便于测试和日志展示。"""

    return max(1, math.ceil(seconds * 1_000))
