"""Haystack RAG Pipeline 组装包。"""

from __future__ import annotations

import os


# Haystack 导入时会初始化遥测目录；服务默认不发送遥测，也不写运行用户目录。
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "false")
