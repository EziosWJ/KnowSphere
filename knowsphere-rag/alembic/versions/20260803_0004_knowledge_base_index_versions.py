"""为知识库索引建立独立活动版本与向量维度边界。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260803_0004"
down_revision = "20260803_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_base",
        sa.Column("active_index_version", sa.Integer(), nullable=True),
        schema="rag",
    )
    op.create_table(
        "knowledge_base_index_version",
        sa.Column("knowledge_base_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rag_profile_id", sa.String(length=64), nullable=False),
        sa.Column("rag_profile_version", sa.Integer(), nullable=False),
        sa.Column("embedding_model_alias", sa.String(length=128), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("activated_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("version > 0", name="ck_knowledge_base_index_version_positive"),
        sa.CheckConstraint("embedding_dimension IS NULL OR embedding_dimension > 0",
                           name="ck_knowledge_base_index_dimension_positive"),
        sa.CheckConstraint("status IN ('building', 'active', 'retired', 'failed')",
                           name="ck_knowledge_base_index_status"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["rag.knowledge_base.knowledge_base_id"],
                                name="fk_knowledge_base_index_version_knowledge_base", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rag_profile_id", "rag_profile_version"],
                                ["rag.rag_profile.profile_id", "rag.rag_profile.version"],
                                name="fk_knowledge_base_index_version_rag_profile"),
        sa.PrimaryKeyConstraint("knowledge_base_id", "version", name="pk_knowledge_base_index_version"),
        schema="rag",
    )
    op.execute(
        """
        INSERT INTO rag.knowledge_base_index_version (
            knowledge_base_id, version, rag_profile_id, rag_profile_version,
            embedding_model_alias, embedding_dimension, status, activated_at
        )
        SELECT kb.knowledge_base_id, 1, kb.default_rag_profile_id, kb.default_rag_profile_version,
               COALESCE(profile.index_config->>'embedding_model_alias', 'default'),
               NULLIF(profile.index_config->>'embedding_dimension', '')::integer,
               'active', CURRENT_TIMESTAMP
        FROM rag.knowledge_base kb
        JOIN rag.rag_profile profile
          ON profile.profile_id = kb.default_rag_profile_id
         AND profile.version = kb.default_rag_profile_version
        """
    )
    op.execute("UPDATE rag.knowledge_base SET active_index_version = 1")
    op.alter_column("knowledge_base", "active_index_version", nullable=False, schema="rag")
    op.add_column(
        "document_index_version",
        sa.Column("knowledge_base_index_version", sa.Integer(), nullable=True),
        schema="rag",
    )
    op.execute(
        """
        UPDATE rag.document_index_version div
        SET knowledge_base_index_version = kb.active_index_version
        FROM rag.document d
        JOIN rag.knowledge_base kb ON kb.knowledge_base_id = d.knowledge_base_id
        WHERE d.document_id = div.document_id
        """
    )
    op.alter_column("document_index_version", "knowledge_base_index_version", nullable=False, schema="rag")
    op.create_index(
        "ix_document_index_version_knowledge_base_index",
        "document_index_version",
        ["knowledge_base_index_version"],
        schema="rag",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_document_index_version_knowledge_base_index",
        table_name="document_index_version",
        schema="rag",
    )
    op.drop_column("document_index_version", "knowledge_base_index_version", schema="rag")
    op.drop_table("knowledge_base_index_version", schema="rag")
    op.drop_column("knowledge_base", "active_index_version", schema="rag")
