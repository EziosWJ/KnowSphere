"""RAG 自有文档副本的本地存储。"""

from __future__ import annotations

import hashlib
import io
import secrets
from dataclasses import dataclass
from pathlib import Path


class DocumentStorageTooLargeError(ValueError):
    """上传流超过 RAG 配置的大小上限。"""


@dataclass(frozen=True)
class StoredDocument:
    path: str
    content_hash: str
    size: int


class LocalDocumentStorage:
    def __init__(self, root: Path) -> None:
        self._root = root

    def save(self, *, document_id: str, filename: str, content: bytes) -> str:
        stored = self.save_stream(
            document_id=document_id,
            filename=filename,
            stream=io.BytesIO(content),
            max_upload_bytes=max(len(content), 1),
        )
        return stored.path

    def save_stream(
        self,
        *,
        document_id: str,
        filename: str,
        stream: io.BufferedIOBase | io.RawIOBase | io.BytesIO | object,
        max_upload_bytes: int,
    ) -> StoredDocument:
        if max_upload_bytes < 1:
            raise ValueError("上传文件大小限制必须大于 0")
        safe_name = Path(filename).name
        target = self._root / document_id / safe_name
        if target.exists():
            # A retry with the same upstream document ID must not overwrite
            # the original asset before the repository decides whether the
            # command is an idempotent replay or a conflict.
            target = target.parent / f".retry-{secrets.token_hex(8)}" / safe_name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.upload")
        digest = hashlib.sha256()
        size = 0
        try:
            with temporary.open("wb") as output:
                while True:
                    chunk = stream.read(min(64 * 1024, max_upload_bytes - size + 1))  # type: ignore[attr-defined]
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_upload_bytes:
                        raise DocumentStorageTooLargeError("上传文件超过大小限制")
                    output.write(chunk)
                    digest.update(chunk)
            temporary.replace(target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return StoredDocument(path=str(target), content_hash=digest.hexdigest(), size=size)

    def delete(self, storage_path: str) -> None:
        path = Path(storage_path)
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            # 数据库状态才是事实来源；物理副本会由后续清理补偿。
            return
