"""创建由 pgvector-haystack 读写的专用 Document Store。"""

from __future__ import annotations

from alembic import op


revision = "20260812_0007"
down_revision = "20260803_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rag.haystack_documents (
            id varchar(128) PRIMARY KEY,
            embedding vector(1024),
            content text,
            blob_data bytea,
            blob_meta jsonb,
            blob_mime_type varchar(255),
            meta jsonb
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_haystack_documents_keyword
        ON rag.haystack_documents USING gin (to_tsvector('simple', content))
        """
    )
    op.execute(
        """
        CREATE INDEX ix_haystack_documents_embedding_hnsw
        ON rag.haystack_documents USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        """
    )


def downgrade() -> None:
    op.drop_table("haystack_documents", schema="rag")
