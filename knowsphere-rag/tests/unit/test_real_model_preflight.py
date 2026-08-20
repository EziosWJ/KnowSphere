from __future__ import annotations

import pytest

from knowsphere_rag.bootstrap.config import ModelEndpointSettings, ModelSettings, Settings
from knowsphere_rag.real_models_preflight import (
    RealModelConfigurationError,
    validate_real_model_configuration,
)


def _endpoint(name: str) -> ModelEndpointSettings:
    return ModelEndpointSettings(
        base_url=f"https://{name}.models.example",
        model=f"{name}-model",
        api_key=f"{name}-key",
        health_url=f"https://{name}.models.example/health",
    )


def test_real_model_preflight_reports_only_missing_reranker_settings() -> None:
    settings = Settings(
        models=ModelSettings(
            embedding=_endpoint("embedding"),
            chat=_endpoint("chat"),
            reranker=ModelEndpointSettings(),
        )
    )

    with pytest.raises(RealModelConfigurationError) as caught:
        validate_real_model_configuration(settings)

    assert caught.value.missing == (
        "RAG_RERANKER_BASE_URL",
        "RAG_RERANKER_MODEL",
        "RAG_RERANKER_API_KEY",
        "RAG_RERANKER_HEALTH_URL",
    )


def test_real_model_preflight_rejects_repository_mock_endpoints() -> None:
    settings = Settings(
        models=ModelSettings(
            embedding=ModelEndpointSettings(
                base_url="http://mock-models:9000",
                model="mock-embedding",
                api_key="test-key",
                health_url="http://mock-models:9000/health",
            ),
            reranker=_endpoint("reranker"),
            chat=_endpoint("chat"),
        )
    )

    with pytest.raises(RealModelConfigurationError) as caught:
        validate_real_model_configuration(settings)

    assert caught.value.invalid == ("RAG_EMBEDDING_BASE_URL", "RAG_EMBEDDING_HEALTH_URL")


def test_real_model_preflight_accepts_three_complete_real_model_endpoints() -> None:
    validate_real_model_configuration(
        Settings(
            models=ModelSettings(
                embedding=_endpoint("embedding"),
                reranker=_endpoint("reranker"),
                chat=_endpoint("chat"),
            )
        )
    )
