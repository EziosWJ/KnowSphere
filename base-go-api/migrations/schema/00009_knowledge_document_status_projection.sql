-- +goose Up
ALTER TABLE knowledge_document
    DROP CONSTRAINT ck_knowledge_document_status;

ALTER TABLE knowledge_document
    ADD CONSTRAINT ck_knowledge_document_status CHECK (status IN ('active', 'deleting', 'deleted'));

ALTER TABLE knowledge_document
    ADD COLUMN rag_chunk_count INTEGER,
    ADD COLUMN rag_attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN rag_queued_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN rag_started_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN rag_finished_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN last_refreshed_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE knowledge_document
    ADD CONSTRAINT ck_knowledge_document_rag_chunk_count_positive CHECK (
        rag_chunk_count IS NULL OR rag_chunk_count > 0
    ),
    ADD CONSTRAINT ck_knowledge_document_rag_attempts_nonnegative CHECK (rag_attempts >= 0);

-- +goose Down
ALTER TABLE knowledge_document
    DROP CONSTRAINT ck_knowledge_document_rag_attempts_nonnegative,
    DROP CONSTRAINT ck_knowledge_document_rag_chunk_count_positive;

ALTER TABLE knowledge_document
    DROP COLUMN last_refreshed_at,
    DROP COLUMN rag_finished_at,
    DROP COLUMN rag_started_at,
    DROP COLUMN rag_queued_at,
    DROP COLUMN rag_attempts,
    DROP COLUMN rag_chunk_count;

ALTER TABLE knowledge_document
    DROP CONSTRAINT ck_knowledge_document_status;

ALTER TABLE knowledge_document
    ADD CONSTRAINT ck_knowledge_document_status CHECK (status IN ('active', 'deleted'));
