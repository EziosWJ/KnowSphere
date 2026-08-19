"""针对隔离 pgvector 实例的 migration 结果验证。"""

from __future__ import annotations

import psycopg

from knowsphere_rag.bootstrap.config import load_settings


def test_migration_creates_only_rag_schema_and_default_profile() -> None:
    settings = load_settings()
    with psycopg.connect(settings.database.psycopg_url()) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            assert cursor.fetchone() == ("vector",)
            cursor.execute("SELECT to_regclass('rag.rag_profile')")
            assert cursor.fetchone() == ("rag.rag_profile",)
            cursor.execute(
                "SELECT count(*) FROM rag.rag_profile "
                "WHERE profile_id = 'profile_01J5P1D5RAGDEFAULT0000000' AND version = 1"
            )
            assert cursor.fetchone() == (1,)
            cursor.execute(
                "SELECT index_config->>'embedding_dimension' FROM rag.rag_profile "
                "WHERE profile_id = 'profile_01J5P1D5RAGDEFAULT0000000' AND version = 1"
            )
            assert cursor.fetchone() == ("1024",)
            cursor.execute("SELECT to_regclass('rag.haystack_documents')")
            assert cursor.fetchone() == ("rag.haystack_documents",)
            cursor.execute("SELECT version_num FROM rag.alembic_version")
            assert cursor.fetchone() == ("20260818_0012",)
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'rag' AND table_name = 'index_job' "
                "AND column_name IN ('error_stage', 'error_message', 'lease_expires_at', 'last_claimed_by', 'claim_token') "
                "ORDER BY column_name"
            )
            assert cursor.fetchall() == [
                ("claim_token",),
                ("error_message",),
                ("error_stage",),
                ("last_claimed_by",),
                ("lease_expires_at",),
            ]
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'rag' AND table_name = 'document_index_version' "
                "AND column_name = 'published_claim_token'"
            )
            assert cursor.fetchall() == [("published_claim_token",)]
            cursor.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'rag' "
                "AND indexname = 'ix_haystack_documents_embedding_hnsw'"
            )
            assert "USING hnsw" in cursor.fetchone()[0]
            cursor.execute("SELECT to_regclass('rag.chunk')")
            assert cursor.fetchone() == (None,)
            cursor.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name LIKE 'rag_%'"
            )
            assert cursor.fetchone() == (0,)
