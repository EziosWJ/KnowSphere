"""RAG 对外资源的稳定前缀 ULID。"""

from __future__ import annotations

import secrets
import time


_CROCKFORD_BASE32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_prefixed_ulid(prefix: str) -> str:
    """生成时间有序的 ULID，并保留资源类型前缀。"""

    if not prefix or not prefix.endswith("_"):
        raise ValueError("资源 ID 前缀必须以 '_' 结尾")
    value = (int(time.time_ns() // 1_000_000) << 80) | secrets.randbits(80)
    encoded = "".join(
        _CROCKFORD_BASE32[(value >> shift) & 0b11111] for shift in range(125, -1, -5)
    )
    return f"{prefix}{encoded}"

