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
