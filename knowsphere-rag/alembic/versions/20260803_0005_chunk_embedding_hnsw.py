"""为稠密向量召回建立余弦 HNSW 索引。"""

from __future__ import annotations

from alembic import op


revision = "20260803_0005"
down_revision = "20260803_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # V0.1 默认使用 1024 维中文 Embedding；pgvector HNSW 必须声明维度。
    op.execute(
        """
        UPDATE rag.rag_profile
        SET index_config = jsonb_set(index_config, '{embedding_dimension}', '1024'::jsonb, true)
        WHERE profile_id = 'profile_01J5P1D5RAGDEFAULT0000000'
          AND version = 1
          AND NOT index_config ? 'embedding_dimension'
        """
    )
    op.execute(
        """
        UPDATE rag.knowledge_base_index_version index_version
        SET embedding_dimension = 1024
        FROM rag.rag_profile profile
        WHERE index_version.rag_profile_id = profile.profile_id
          AND index_version.rag_profile_version = profile.version
          AND profile.profile_id = 'profile_01J5P1D5RAGDEFAULT0000000'
          AND profile.version = 1
          AND index_version.embedding_dimension IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX ix_chunk_embedding_hnsw
        ON rag.chunk USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        WHERE vector_dims(embedding) = 1024
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX rag.ix_chunk_embedding_hnsw")
