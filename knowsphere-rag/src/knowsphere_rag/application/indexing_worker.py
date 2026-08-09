"""单进程、持久化任务驱动的文档索引 Worker。"""

from __future__ import annotations

from typing import Protocol

from knowsphere_rag.domain.documents import Chunk, ClaimedIndexJob
from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.infrastructure.model_clients import ModelClientError
from knowsphere_rag.pipelines.document_parser import DocumentParseError, HaystackDocumentParser, TokenChunker


class EmbeddingPort(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class IndexingRepository(Protocol):
    async def claim_next_job(self) -> ClaimedIndexJob | None: ...

    async def complete_job(self, claimed: ClaimedIndexJob, chunks: list[Chunk]) -> None: ...

    async def fail_job(self, claimed: ClaimedIndexJob, error_code: str) -> None: ...


class DocumentIndexWorker:
    def __init__(
        self,
        repository: IndexingRepository,
        embedding: EmbeddingPort,
        *,
        parser: HaystackDocumentParser | None = None,
        chunker: TokenChunker | None = None,
    ) -> None:
        self._repository = repository
        self._embedding = embedding
        self._parser = parser or HaystackDocumentParser()
        self._chunker = chunker or TokenChunker()

    async def run_once(self) -> bool:
        claimed = await self._repository.claim_next_job()
        if claimed is None:
            return False
        try:
            chunks = await self._index(claimed)
            await self._repository.complete_job(claimed, chunks)
        except DocumentParseError:
            await self._repository.fail_job(claimed, "DOCUMENT_PARSE_FAILED")
        except (ModelClientError, ValueError):
            await self._repository.fail_job(claimed, "EMBEDDING_FAILED")
        except Exception:
            await self._repository.fail_job(claimed, "INDEXING_FAILED")
        return True

    async def _index(self, claimed: ClaimedIndexJob) -> list[Chunk]:
        config = claimed.index_config
        contents = self._chunker.split(
            self._parser.extract(claimed.document.storage_path, claimed.document.media_type),
            chunk_size=int(config.get("chunk_size", 800)),
            chunk_overlap=int(config.get("chunk_overlap", 100)),
        )
        embeddings = await self._embedding.embed(contents)
        if len(embeddings) != len(contents) or not all(embedding for embedding in embeddings):
            raise ValueError("Embedding 数量或维度无效")
        return [
            Chunk(
                chunk_id=new_prefixed_ulid("chunk_"),
                document_id=claimed.document.document_id,
                document_index_version=claimed.index_version.version,
                ordinal=ordinal,
                content=content,
                metadata=claimed.document.metadata,
                embedding=embedding,
            )
            for ordinal, (content, embedding) in enumerate(zip(contents, embeddings, strict=True))
        ]
