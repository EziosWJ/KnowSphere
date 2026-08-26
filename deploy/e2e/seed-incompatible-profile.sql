INSERT INTO rag.rag_profile (
    profile_id, version, name, index_config, retrieval_config, generation_config, status
) VALUES (
    'profile_t9_incompatible',
    1,
    'T9 incompatible Mock Profile',
    '{"chunk_size": 800, "chunk_overlap": 100, "embedding_model_alias": "t9-other", "embedding_dimension": 1024}'::jsonb,
    '{"top_k": 10, "rerank_top_k": 5, "query_rewrite_enabled": false}'::jsonb,
    '{"context_max_tokens": 6000}'::jsonb,
    'enabled'
)
ON CONFLICT (profile_id, version) DO UPDATE
SET status = 'enabled';

-- Keep this fixture outside the product create API: ordinary create always
-- selects the service default profile, while this row supplies a durable
-- incompatible execution profile for the joint-trial rejection contract.
INSERT INTO rag.knowledge_base (
    knowledge_base_id, name, description, status,
    default_rag_profile_id, default_rag_profile_version, active_index_version
) VALUES (
    'kb_t9_incompatible_profile',
    'T9 incompatible profile fixture',
    NULL,
    'enabled',
    'profile_t9_incompatible',
    1,
    1
)
ON CONFLICT (knowledge_base_id) DO UPDATE SET
    status = 'enabled',
    default_rag_profile_id = EXCLUDED.default_rag_profile_id,
    default_rag_profile_version = EXCLUDED.default_rag_profile_version,
    active_index_version = 1;

INSERT INTO rag.knowledge_base_index_version (
    knowledge_base_id, version, rag_profile_id, rag_profile_version,
    embedding_model_alias, embedding_dimension, status, activated_at
) VALUES (
    'kb_t9_incompatible_profile',
    1,
    'profile_t9_incompatible',
    1,
    't9-other',
    1024,
    'active',
    CURRENT_TIMESTAMP
)
ON CONFLICT (knowledge_base_id, version) DO UPDATE SET
    rag_profile_id = EXCLUDED.rag_profile_id,
    rag_profile_version = EXCLUDED.rag_profile_version,
    embedding_model_alias = EXCLUDED.embedding_model_alias,
    embedding_dimension = EXCLUDED.embedding_dimension,
    status = 'active',
    activated_at = CURRENT_TIMESTAMP;

-- The Go preflight requires an active, succeeded product projection. The RAG
-- retrieval repository likewise needs one indexed document key before it can
-- reach the profile-compatibility check.
INSERT INTO rag.document (
    document_id, knowledge_base_id, filename, media_type, content_hash,
    storage_path, rag_profile_id, rag_profile_version, status,
    active_index_version, metadata, idempotency_key
) VALUES (
    'doc_t9_incompatible_profile',
    'kb_t9_incompatible_profile',
    't9-incompatible.md',
    'text/markdown',
    repeat('f', 64),
    '/var/lib/knowsphere-rag/documents/t9-incompatible.md',
    'profile_t9_incompatible',
    1,
    'indexed',
    1,
    '{}'::jsonb,
    't9-incompatible-profile-fixture'
)
ON CONFLICT (document_id) DO UPDATE SET
    status = 'indexed',
    active_index_version = 1,
    rag_profile_id = EXCLUDED.rag_profile_id,
    rag_profile_version = EXCLUDED.rag_profile_version;

INSERT INTO rag.document_index_version (
    document_id, version, rag_profile_id, rag_profile_version,
    content_hash, status, chunk_count, knowledge_base_index_version
) VALUES (
    'doc_t9_incompatible_profile',
    1,
    'profile_t9_incompatible',
    1,
    repeat('f', 64),
    'indexed',
    1,
    1
)
ON CONFLICT (document_id, version) DO UPDATE SET
    rag_profile_id = EXCLUDED.rag_profile_id,
    rag_profile_version = EXCLUDED.rag_profile_version,
    content_hash = EXCLUDED.content_hash,
    status = 'indexed',
    chunk_count = 1,
    knowledge_base_index_version = 1;

INSERT INTO knowledge_base (
    knowledge_base_id, name, description, status,
    rag_profile_id, rag_profile_version, sync_status,
    rag_active_index_version, embedding_model_alias, embedding_dimension
) VALUES (
    'kb_t9_incompatible_profile',
    'T9 incompatible profile fixture',
    NULL,
    'active',
    'profile_t9_incompatible',
    1,
    'succeeded',
    1,
    't9-other',
    1024
)
ON CONFLICT (knowledge_base_id) DO UPDATE SET
    status = 'active',
    rag_profile_id = EXCLUDED.rag_profile_id,
    rag_profile_version = EXCLUDED.rag_profile_version,
    sync_status = 'succeeded',
    rag_active_index_version = 1,
    embedding_model_alias = EXCLUDED.embedding_model_alias,
    embedding_dimension = EXCLUDED.embedding_dimension;
