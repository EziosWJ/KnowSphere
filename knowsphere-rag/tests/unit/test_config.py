from __future__ import annotations

from pathlib import Path

from knowsphere_rag.bootstrap.config import load_settings


def test_loads_yaml_then_environment_specific_yaml_then_rag_environment(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        """
service:
  port: 8100
database:
  url: postgresql://localhost:5432/base
  username: base
  password: from-base
""",
        encoding="utf-8",
    )
    (tmp_path / "config.test.yaml").write_text(
        """
service:
  port: 8200
database:
  password: from-environment-yaml
""",
        encoding="utf-8",
    )

    settings = load_settings(
        config_dir=tmp_path,
        environ={
            "APP_ENV": "test",
            "RAG_DATABASE__PASSWORD": "from-rag-environment",
            "RAG_INTERNAL_API_KEY": "internal-key",
        },
    )

    assert settings.service.port == 8200
    assert settings.database.password == "from-rag-environment"
    assert settings.security.internal_api_key == "internal-key"


def test_request_budget_requires_cleanup_margin(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "request:\n  budget_seconds: 2\n  cleanup_margin_seconds: 2\n",
        encoding="utf-8",
    )

    import pytest

    with pytest.raises(ValueError, match="cleanup_margin_seconds"):
        load_settings(config_dir=tmp_path, environ={})


def test_asyncpg_url_uses_configured_credentials_and_drops_sslmode(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        """
database:
  url: postgresql://db.example:5432/rag?sslmode=disable
  username: rag user
  password: secret/value
""",
        encoding="utf-8",
    )

    settings = load_settings(config_dir=tmp_path, environ={})

    assert settings.database.psycopg_url() == (
        "postgresql://rag%20user:secret%2Fvalue@db.example:5432/rag?sslmode=disable"
    )
    assert settings.database.alembic_url() == (
        "postgresql+psycopg://rag%20user:secret%2Fvalue@db.example:5432/rag?sslmode=disable"
    )
    assert settings.database.asyncpg_url() == (
        "postgresql://rag%20user:secret%2Fvalue@db.example:5432/rag"
    )
