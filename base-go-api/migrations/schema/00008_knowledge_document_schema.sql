-- +goose Up
CREATE TABLE knowledge_document (
    document_id VARCHAR(64) PRIMARY KEY,
    knowledge_base_id VARCHAR(64) NOT NULL,
    file_id BIGINT NOT NULL,
    original_name VARCHAR(255) NOT NULL,
    mime_type VARCHAR(128) NOT NULL,
    file_size BIGINT NOT NULL,
    file_md5 VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    index_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    idempotency_key VARCHAR(128) NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    rag_index_version INTEGER,
    rag_job_id VARCHAR(64),
    sync_error_stage VARCHAR(64),
    sync_error_code VARCHAR(128),
    sync_error_message VARCHAR(500),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_knowledge_document_knowledge_base
        FOREIGN KEY (knowledge_base_id) REFERENCES knowledge_base (knowledge_base_id),
    CONSTRAINT fk_knowledge_document_file
        FOREIGN KEY (file_id) REFERENCES sys_file (id),
    CONSTRAINT ck_knowledge_document_id_prefix CHECK (document_id LIKE 'doc\_%'),
    CONSTRAINT ck_knowledge_document_name_not_blank CHECK (length(trim(original_name)) > 0),
    CONSTRAINT ck_knowledge_document_size_positive CHECK (file_size > 0),
    CONSTRAINT ck_knowledge_document_file_md5 CHECK (file_md5 ~ '^[0-9A-Fa-f]{32}$'),
    CONSTRAINT ck_knowledge_document_status CHECK (status IN ('active', 'deleted')),
    CONSTRAINT ck_knowledge_document_index_status CHECK (
        index_status IN ('pending', 'queued', 'running', 'succeeded', 'failed')
    ),
    CONSTRAINT ck_knowledge_document_idempotency_not_blank CHECK (length(trim(idempotency_key)) > 0),
    CONSTRAINT ck_knowledge_document_metadata_not_blank CHECK (length(trim(metadata)) > 0),
    CONSTRAINT ck_knowledge_document_rag_index_version_positive CHECK (
        rag_index_version IS NULL OR rag_index_version > 0
    ),
    CONSTRAINT uk_knowledge_document_file UNIQUE (file_id),
    CONSTRAINT uk_knowledge_document_idempotency UNIQUE (knowledge_base_id, idempotency_key)
);

CREATE INDEX idx_knowledge_document_base_status_created
    ON knowledge_document (knowledge_base_id, status, created_at DESC, document_id DESC);
CREATE INDEX idx_knowledge_document_index_status_updated
    ON knowledge_document (index_status, updated_at ASC, document_id ASC);

-- +goose Down
DROP TABLE IF EXISTS knowledge_document;
