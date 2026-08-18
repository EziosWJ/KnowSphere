"""移除 Haystack Document Store 验收后的旧分块表。"""

from __future__ import annotations

from alembic import op


revision = "20260812_0008"
down_revision = "20260812_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM rag.chunk LIMIT 1) THEN
                RAISE EXCEPTION
                    'rag.chunk 仍有数据；请先升级到 20260812_0007，使用新 Pipeline 完成全量重索引并验收，再升级到 head';
            END IF;
        END
        $$
        """
    )
    op.drop_table("chunk", schema="rag")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE rag.chunk (
            chunk_id varchar(64) PRIMARY KEY,
            document_id varchar(64) NOT NULL,
            document_index_version integer NOT NULL,
            ordinal integer NOT NULL,
            content text NOT NULL,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            embedding vector,
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_chunk_document_index_version
              FOREIGN KEY (document_id, document_index_version)
              REFERENCES rag.document_index_version (document_id, version) ON DELETE CASCADE,
            CONSTRAINT uq_chunk_document_ordinal UNIQUE (document_id, document_index_version, ordinal)
        )
        """
    )
    op.create_index(
        "ix_chunk_document_version",
        "chunk",
        ["document_id", "document_index_version"],
        schema="rag",
    )
    op.execute(
        """
        CREATE INDEX ix_chunk_embedding_hnsw
        ON rag.chunk USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        WHERE vector_dims(embedding) = 1024
        """
    )
