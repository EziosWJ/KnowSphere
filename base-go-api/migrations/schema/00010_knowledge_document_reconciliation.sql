-- +goose Up
ALTER TABLE knowledge_document
    ADD COLUMN rag_target_index_version INTEGER,
    ADD COLUMN reconcile_next_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN reconcile_claimed_by VARCHAR(128) NOT NULL DEFAULT '',
    ADD COLUMN reconcile_claimed_until TIMESTAMP WITH TIME ZONE,
    ADD CONSTRAINT ck_knowledge_document_rag_target_index_version_positive CHECK (
        rag_target_index_version IS NULL OR rag_target_index_version > 0
    );

CREATE INDEX idx_knowledge_document_reconciliation
    ON knowledge_document (status, index_status, reconcile_next_at, reconcile_claimed_until, updated_at, document_id);

-- +goose Down
DROP INDEX IF EXISTS idx_knowledge_document_reconciliation;

ALTER TABLE knowledge_document
    DROP CONSTRAINT ck_knowledge_document_rag_target_index_version_positive,
    DROP COLUMN reconcile_claimed_until,
    DROP COLUMN reconcile_claimed_by,
    DROP COLUMN reconcile_next_at,
    DROP COLUMN rag_target_index_version;
