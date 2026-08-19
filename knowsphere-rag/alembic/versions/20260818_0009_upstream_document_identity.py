"""约束上游知识库与知识文档使用稳定资源前缀。"""

from __future__ import annotations

from alembic import op


revision = "20260818_0009"
down_revision = "20260812_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_document_id_prefix",
        "document",
        "document_id LIKE 'doc\\_%'",
        schema="rag",
    )
    op.create_check_constraint(
        "ck_document_knowledge_base_id_prefix",
        "document",
        "knowledge_base_id LIKE 'kb\\_%'",
        schema="rag",
    )


def downgrade() -> None:
    op.drop_constraint("ck_document_knowledge_base_id_prefix", "document", schema="rag")
    op.drop_constraint("ck_document_id_prefix", "document", schema="rag")
