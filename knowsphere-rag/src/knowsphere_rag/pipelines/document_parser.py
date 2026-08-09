"""仅处理 V0.1 支持的基础文本文件，并以 token 窗口分块。"""

from __future__ import annotations

import os
import re
from pathlib import Path

# Haystack 在导入时会初始化遥测目录；服务默认关闭遥测，避免写入运行用户目录。
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "false")

from haystack.components.converters import DOCXToDocument, PyPDFToDocument, TextFileToDocument


class DocumentParseError(ValueError):
    pass


class HaystackDocumentParser:
    def extract(self, storage_path: str, media_type: str) -> str:
        source = str(Path(storage_path))
        if media_type == "application/pdf":
            result = PyPDFToDocument().run(sources=[source])
        elif media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            result = DOCXToDocument().run(sources=[source])
        elif media_type in {"text/plain", "text/markdown"}:
            result = TextFileToDocument().run(sources=[source])
        else:
            raise DocumentParseError("不支持的文档媒体类型")
        content = "\n\n".join(document.content or "" for document in result["documents"]).strip()
        if not content:
            raise DocumentParseError("文档未提取到可索引文本")
        return content


class TokenChunker:
    """保留原文片段，以拉丁词与单个 CJK 字符为近似 token。"""

    _token = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9_]+|[^\s]", re.UNICODE)

    def split(self, content: str, *, chunk_size: int = 800, chunk_overlap: int = 100) -> list[str]:
        if chunk_size < 1 or not 0 <= chunk_overlap < chunk_size:
            raise ValueError("分块参数无效")
        matches = list(self._token.finditer(content))
        if not matches:
            raise DocumentParseError("文档未提取到可索引文本")
        chunks: list[str] = []
        step = chunk_size - chunk_overlap
        for start in range(0, len(matches), step):
            selected = matches[start : start + chunk_size]
            if not selected:
                break
            chunk = content[selected[0].start() : selected[-1].end()].strip()
            if chunk:
                chunks.append(chunk)
            if start + chunk_size >= len(matches):
                break
        return chunks
