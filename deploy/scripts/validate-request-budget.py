#!/usr/bin/env python3
"""Validate the cross-service trial request budget wiring before Compose starts."""

from __future__ import annotations

import re
import sys
from pathlib import Path


DURATION = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ns|us|µs|ms|s|m|h)\s*$")
UNIT_SECONDS = {
    "ns": 1e-9,
    "us": 1e-6,
    "µs": 1e-6,
    "ms": 1e-3,
    "s": 1.0,
    "m": 60.0,
    "h": 3600.0,
}


def read_env(*paths: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for path in paths:
        if not path.is_file():
            raise SystemExit(f"缺少环境文件：{path}")
        for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise SystemExit(f"环境文件 {path}:{line_number} 不是 KEY=VALUE")
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    return values


def duration(values: dict[str, str], name: str, default: str) -> float:
    value = values.get(name, default)
    match = DURATION.fullmatch(value)
    if match is None:
        raise SystemExit(f"{name} 必须是 Go duration（例如 12s），当前为 {value!r}")
    return float(match.group(1)) * UNIT_SECONDS[match.group(2)]


def seconds(values: dict[str, str], name: str, default: str) -> float:
    value = values.get(name, default)
    try:
        parsed = float(value)
    except ValueError as exc:
        raise SystemExit(f"{name} 必须是秒数，当前为 {value!r}") from exc
    if parsed < 0:
        raise SystemExit(f"{name} 不能为负数，当前为 {value!r}")
    return parsed


def validate(values: dict[str, str]) -> list[str]:
    go_timeout = duration(values, "RAG_REQUEST_TIMEOUT", "10s")
    go_budget = duration(values, "RAG_REQUEST_BUDGET", "12s")
    go_cleanup = duration(values, "RAG_CLEANUP_MARGIN", "1s")
    response_margin = duration(values, "RAG_RESPONSE_MARGIN", "1s")
    write_timeout = duration(values, "API_HTTP_WRITE_TIMEOUT", "15s")
    rag_budget = seconds(values, "RAG_REQUEST_BUDGET_SECONDS", "12")
    rag_cleanup = seconds(values, "RAG_REQUEST_CLEANUP_MARGIN_SECONDS", "1")

    errors: list[str] = []
    if go_timeout > go_budget:
        errors.append("RAG_REQUEST_TIMEOUT 不能大于 RAG_REQUEST_BUDGET")
    if go_cleanup >= go_budget:
        errors.append("RAG_CLEANUP_MARGIN 必须小于 RAG_REQUEST_BUDGET")
    if write_timeout <= go_budget + response_margin:
        errors.append("API_HTTP_WRITE_TIMEOUT 必须大于 RAG_REQUEST_BUDGET + RAG_RESPONSE_MARGIN")
    if rag_cleanup >= rag_budget:
        errors.append("RAG_REQUEST_CLEANUP_MARGIN_SECONDS 必须小于 RAG_REQUEST_BUDGET_SECONDS")
    if abs(go_budget - rag_budget) > 1e-6:
        errors.append("Go 与 RAG 的完整请求预算必须一致（RAG_REQUEST_BUDGET[_SECONDS]）")
    if abs(go_cleanup - rag_cleanup) > 1e-6:
        errors.append("Go 与 RAG 的清理余量必须一致（RAG_CLEANUP_MARGIN[_SECONDS]）")
    return errors


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(f"用法：{argv[0]} SOURCE_ENV [OVERLAY_ENV]", file=sys.stderr)
        return 2
    values = read_env(*(Path(value) for value in argv[1:]))
    errors = validate(values)
    if errors:
        for error in errors:
            print(f"预算配置错误：{error}", file=sys.stderr)
        return 1
    print("请求预算配置有效：Go/RAG 完整预算、清理余量、客户端和 HTTP 响应余量关系满足门禁。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
