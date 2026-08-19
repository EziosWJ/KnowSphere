"""为索引任务增加可恢复的租约和最后领取身份。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260818_0012"
down_revision = "20260818_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "index_job",
        sa.Column(
            "lease_expires_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=True,
        ),
        schema="rag",
    )
    op.add_column(
        "index_job",
        sa.Column("last_claimed_by", sa.String(length=128), nullable=True),
        schema="rag",
    )
    op.add_column(
        "index_job",
        sa.Column("claim_token", sa.String(length=128), nullable=True),
        schema="rag",
    )
    op.add_column(
        "document_index_version",
        sa.Column("published_claim_token", sa.String(length=128), nullable=True),
        schema="rag",
    )
    op.create_check_constraint(
        "ck_index_job_attempts_nonnegative",
        "index_job",
        "attempts >= 0",
        schema="rag",
    )
    op.create_index(
        "ix_index_job_claimable",
        "index_job",
        ["status", "lease_expires_at", "queued_at"],
        schema="rag",
    )


def downgrade() -> None:
    op.drop_index("ix_index_job_claimable", table_name="index_job", schema="rag")
    op.drop_constraint(
        "ck_index_job_attempts_nonnegative", "index_job", schema="rag"
    )
    op.drop_column("index_job", "last_claimed_by", schema="rag")
    op.drop_column("index_job", "claim_token", schema="rag")
    op.drop_column("document_index_version", "published_claim_token", schema="rag")
    op.drop_column("index_job", "lease_expires_at", schema="rag")
