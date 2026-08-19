"""RAG 内部 API 的静态密钥验证。"""

from __future__ import annotations

import hmac

from fastapi import Depends, Request, status
from fastapi.security import APIKeyHeader

from knowsphere_rag.api.errors import ApiError


internal_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def require_internal_api_key(
    request: Request,
    provided_key: str | None = Depends(internal_api_key_header),
) -> None:
    expected_key = request.app.state.settings.security.internal_api_key
    if not expected_key or not expected_key.strip():
        raise ApiError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="INTERNAL_API_KEY_NOT_CONFIGURED",
            message="RAG 内部 API Key 未配置",
            stage="authentication",
        )
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise ApiError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="UNAUTHORIZED",
            message="无效的 API Key",
            stage="authentication",
        )
