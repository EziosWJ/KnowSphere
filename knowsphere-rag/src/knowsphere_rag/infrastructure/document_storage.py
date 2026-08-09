"""RAG 自有文档副本的本地存储。"""

from __future__ import annotations

from pathlib import Path


class LocalDocumentStorage:
    def __init__(self, root: Path) -> None:
        self._root = root

    def save(self, *, document_id: str, filename: str, content: bytes) -> str:
        safe_name = Path(filename).name
        target = self._root / document_id / safe_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return str(target)

    def delete(self, storage_path: str) -> None:
        path = Path(storage_path)
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            # 数据库状态才是事实来源；物理副本会由后续清理补偿。
            return
