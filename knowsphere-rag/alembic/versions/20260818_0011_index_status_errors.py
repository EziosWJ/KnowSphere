"""为索引任务查询保存可安全展示的执行错误阶段与消息。"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260818_0011"
down_revision = "20260818_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "index_job",
        sa.Column("error_stage", sa.String(length=64), nullable=True),
        schema="rag",
    )
    op.add_column(
        "index_job",
        sa.Column("error_message", sa.String(length=500), nullable=True),
        schema="rag",
    )


def downgrade() -> None:
    op.drop_column("index_job", "error_message", schema="rag")
    op.drop_column("index_job", "error_stage", schema="rag")
