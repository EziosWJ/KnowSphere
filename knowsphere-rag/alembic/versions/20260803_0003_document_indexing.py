"""添加文档、索引版本、分块和持久化索引任务。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260803_0003"
down_revision = "20260803_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document",
        sa.Column("document_id", sa.String(length=64), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=64), nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("media_type", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("rag_profile_id", sa.String(length=64), nullable=False),
        sa.Column("rag_profile_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("active_index_version", sa.Integer(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("status IN ('queued', 'indexing', 'indexed', 'failed')",
                           name="ck_document_status"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["rag.knowledge_base.knowledge_base_id"],
                                name="fk_document_knowledge_base", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rag_profile_id", "rag_profile_version"],
                                ["rag.rag_profile.profile_id", "rag.rag_profile.version"],
                                name="fk_document_rag_profile"),
        sa.PrimaryKeyConstraint("document_id", name="pk_document"),
        sa.UniqueConstraint("knowledge_base_id", "content_hash", "rag_profile_id", "rag_profile_version",
                            name="uq_document_dedup"),
        sa.UniqueConstraint("knowledge_base_id", "idempotency_key", name="uq_document_idempotency"),
        schema="rag",
    )
    op.create_table(
        "document_index_version",
        sa.Column("document_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rag_profile_id", sa.String(length=64), nullable=False),
        sa.Column("rag_profile_version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("version > 0", name="ck_document_index_version_positive"),
        sa.CheckConstraint("status IN ('queued', 'indexing', 'indexed', 'failed')",
                           name="ck_document_index_status"),
        sa.ForeignKeyConstraint(["document_id"], ["rag.document.document_id"],
                                name="fk_document_index_version_document", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rag_profile_id", "rag_profile_version"],
                                ["rag.rag_profile.profile_id", "rag.rag_profile.version"],
                                name="fk_document_index_version_rag_profile"),
        sa.PrimaryKeyConstraint("document_id", "version", name="pk_document_index_version"),
        schema="rag",
    )
    op.create_table(
        "index_job",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("document_id", sa.String(length=64), nullable=False),
        sa.Column("document_index_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("queued_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("started_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')",
                           name="ck_index_job_status"),
        sa.ForeignKeyConstraint(["document_id", "document_index_version"],
                                ["rag.document_index_version.document_id",
                                 "rag.document_index_version.version"],
                                name="fk_index_job_document_index_version", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("job_id", name="pk_index_job"),
        sa.UniqueConstraint("document_id", "document_index_version", name="uq_index_job_document_version"),
        schema="rag",
    )
    op.create_index("ix_index_job_pending", "index_job", ["status", "queued_at"], schema="rag")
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
    op.create_index("ix_chunk_document_version", "chunk", ["document_id", "document_index_version"], schema="rag")


def downgrade() -> None:
    op.drop_table("chunk", schema="rag")
    op.drop_index("ix_index_job_pending", table_name="index_job", schema="rag")
    op.drop_table("index_job", schema="rag")
    op.drop_table("document_index_version", schema="rag")
    op.drop_table("document", schema="rag")
