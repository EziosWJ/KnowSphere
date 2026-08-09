"""添加知识库与 Profile 状态。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260803_0002"
down_revision = "20260803_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rag_profile",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="enabled"),
        schema="rag",
    )
    op.create_check_constraint(
        "ck_rag_profile_status",
        "rag_profile",
        "status IN ('enabled', 'disabled')",
        schema="rag",
    )
    op.create_table(
        "knowledge_base",
        sa.Column("knowledge_base_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="enabled",
        ),
        sa.Column("default_rag_profile_id", sa.String(length=64), nullable=False),
        sa.Column("default_rag_profile_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("status IN ('enabled', 'disabled')", name="ck_knowledge_base_status"),
        sa.ForeignKeyConstraint(
            ["default_rag_profile_id", "default_rag_profile_version"],
            ["rag.rag_profile.profile_id", "rag.rag_profile.version"],
            name="fk_knowledge_base_default_rag_profile",
        ),
        sa.PrimaryKeyConstraint("knowledge_base_id", name="pk_knowledge_base"),
        sa.UniqueConstraint("name", name="uq_knowledge_base_name"),
        schema="rag",
    )


def downgrade() -> None:
    op.drop_table("knowledge_base", schema="rag")
    op.drop_constraint("ck_rag_profile_status", "rag_profile", schema="rag", type_="check")
    op.drop_column("rag_profile", "status", schema="rag")
