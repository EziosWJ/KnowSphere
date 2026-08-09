"""持久化最小检索追踪，调试内容仅按请求显式写入。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260803_0006"
down_revision = "20260803_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retrieval_trace",
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("rag_profile_id", sa.String(length=64), nullable=False),
        sa.Column("rag_profile_version", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_indexes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("embedding_model_alias", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reranker_degraded", sa.Boolean(), nullable=False),
        sa.Column("timings_ms", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("candidate_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("debug_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["rag_profile_id", "rag_profile_version"],
                                ["rag.rag_profile.profile_id", "rag.rag_profile.version"],
                                name="fk_retrieval_trace_rag_profile"),
        sa.PrimaryKeyConstraint("request_id", name="pk_retrieval_trace"),
        schema="rag",
    )


def downgrade() -> None:
    op.drop_table("retrieval_trace", schema="rag")
