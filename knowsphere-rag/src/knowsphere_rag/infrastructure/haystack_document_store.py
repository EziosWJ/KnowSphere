"""由 Alembic 管理表结构的官方 pgvector Haystack Document Store。"""

from __future__ import annotations

from haystack.document_stores.errors import DocumentStoreError
from haystack.utils import Secret
from haystack_integrations.document_stores.pgvector import PgvectorDocumentStore

from knowsphere_rag.bootstrap.config import DatabaseSettings


HAYSTACK_DOCUMENT_TABLE = "haystack_documents"
HAYSTACK_EMBEDDING_DIMENSION = 1024
HAYSTACK_KEYWORD_INDEX = "ix_haystack_documents_keyword"
HAYSTACK_HNSW_INDEX = "ix_haystack_documents_embedding_hnsw"


class MigrationManagedPgvectorDocumentStore(PgvectorDocumentStore):
    """使用官方 Store 读写，但禁止其在运行时执行 DDL。"""

    def _initialize_table(self) -> None:
        assert self._cursor is not None
        self._validate_migrated_objects(self._cursor.execute)
        self._table_initialized = True

    async def _initialize_table_async(self) -> None:
        assert self._async_cursor is not None

        async def execute(query: str, params: tuple[str, ...]):
            return await self._async_cursor.execute(query, params)

        await self._validate_migrated_objects_async(execute)
        self._table_initialized = True

    def _validate_migrated_objects(self, execute) -> None:
        table = execute(
            "SELECT to_regclass(%s)", (f"{self.schema_name}.{self.table_name}",)
        ).fetchone()
        if not table or table[0] is None:
            raise DocumentStoreError(
                f"缺少 {self.schema_name}.{self.table_name}；请先执行 Alembic migration"
            )
        indexes = execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = %s AND tablename = %s",
            (self.schema_name, self.table_name),
        ).fetchall()
        self._assert_indexes({row[0] for row in indexes})

    async def _validate_migrated_objects_async(self, execute) -> None:
        table_cursor = await execute(
            "SELECT to_regclass(%s)", (f"{self.schema_name}.{self.table_name}",)
        )
        table = await table_cursor.fetchone()
        if not table or table[0] is None:
            raise DocumentStoreError(
                f"缺少 {self.schema_name}.{self.table_name}；请先执行 Alembic migration"
            )
        index_cursor = await execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = %s AND tablename = %s",
            (self.schema_name, self.table_name),
        )
        indexes = await index_cursor.fetchall()
        self._assert_indexes({row[0] for row in indexes})

    def _assert_indexes(self, indexes: set[str]) -> None:
        expected = {self.keyword_index_name, self.hnsw_index_name}
        missing = sorted(expected - indexes)
        if missing:
            raise DocumentStoreError(
                f"缺少 Haystack Document Store 索引：{', '.join(missing)}；"
                "请先执行 Alembic migration"
            )


def create_haystack_document_store(
    database: DatabaseSettings,
    *,
    embedding_dimension: int = HAYSTACK_EMBEDDING_DIMENSION,
) -> MigrationManagedPgvectorDocumentStore:
    if embedding_dimension != HAYSTACK_EMBEDDING_DIMENSION:
        raise ValueError(
            f"V0.1 Haystack Document Store 仅支持 {HAYSTACK_EMBEDDING_DIMENSION} 维向量；"
            "变更维度需先增加 migration 并完整重建索引"
        )
    return MigrationManagedPgvectorDocumentStore(
        connection_string=Secret.from_token(database.psycopg_url()),
        create_extension=False,
        recreate_table=False,
        schema_name="rag",
        table_name=HAYSTACK_DOCUMENT_TABLE,
        embedding_dimension=embedding_dimension,
        vector_function="cosine_similarity",
        search_strategy="hnsw",
        hnsw_recreate_index_if_exists=False,
        hnsw_index_name=HAYSTACK_HNSW_INDEX,
        keyword_index_name=HAYSTACK_KEYWORD_INDEX,
        language="simple",
    )
