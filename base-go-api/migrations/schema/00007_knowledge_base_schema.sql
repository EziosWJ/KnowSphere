-- +goose Up
CREATE TABLE knowledge_base (
    knowledge_base_id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    rag_profile_id VARCHAR(64) NOT NULL,
    rag_profile_version INTEGER NOT NULL,
    sync_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    sync_error_stage VARCHAR(64),
    sync_error_code VARCHAR(128),
    sync_error_message VARCHAR(500),
    rag_active_index_version INTEGER,
    embedding_model_alias VARCHAR(200),
    embedding_dimension INTEGER,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_knowledge_base_id_prefix CHECK (knowledge_base_id LIKE 'kb\_%'),
    CONSTRAINT ck_knowledge_base_name_not_blank CHECK (length(trim(name)) > 0),
    CONSTRAINT ck_knowledge_base_status CHECK (status IN ('active', 'deleted')),
    CONSTRAINT ck_knowledge_base_profile_version_positive CHECK (rag_profile_version > 0),
    CONSTRAINT ck_knowledge_base_sync_status CHECK (sync_status IN ('pending', 'succeeded', 'failed')),
    CONSTRAINT ck_knowledge_base_embedding_dimension_positive CHECK (
        embedding_dimension IS NULL OR embedding_dimension > 0
    ),
    CONSTRAINT uk_knowledge_base_name UNIQUE (name)
);

CREATE INDEX idx_knowledge_base_status_created
    ON knowledge_base (status, created_at DESC, knowledge_base_id DESC);
CREATE INDEX idx_knowledge_base_sync_status_updated
    ON knowledge_base (sync_status, updated_at ASC, knowledge_base_id ASC);

-- +goose Down
DROP TABLE IF EXISTS knowledge_base;
