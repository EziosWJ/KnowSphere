"""初始化 rag Schema 与默认 RAG Profile。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260803_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # pgvector 是 RAG Schema 的明确运行依赖；扩展自身由数据库级别管理。
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE SCHEMA IF NOT EXISTS rag")
    op.create_table(
        "rag_profile",
        sa.Column("profile_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "index_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "retrieval_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "generation_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("version > 0", name="ck_rag_profile_version_positive"),
        sa.PrimaryKeyConstraint("profile_id", "version", name="pk_rag_profile"),
        schema="rag",
    )
    op.execute(
        """
        INSERT INTO rag.rag_profile (
            profile_id, version, name, index_config, retrieval_config, generation_config
        ) VALUES (
            'profile_01J5P1D5RAGDEFAULT0000000',
            1,
            '系统默认 Profile',
            '{"chunk_size": 800, "chunk_overlap": 100, "embedding_model_alias": "default"}'::jsonb,
            '{"top_k": 10, "rerank_top_k": 5, "query_rewrite_enabled": false}'::jsonb,
            '{"context_max_tokens": 6000}'::jsonb
        )
        ON CONFLICT (profile_id, version) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("rag_profile", schema="rag")
    op.execute("DROP SCHEMA IF EXISTS rag")

