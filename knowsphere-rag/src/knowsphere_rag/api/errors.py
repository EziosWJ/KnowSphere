"""RAG API 的统一错误契约。"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ApiErrorBody(BaseModel):
    code: str
    message: str
    stage: str
    retryable: bool
    details: Any


class ApiErrorEnvelope(BaseModel):
    request_id: str
    error: ApiErrorBody


class ApiError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        stage: str = "api",
        retryable: bool = False,
        details: Any = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.stage = stage
        self.retryable = retryable
        self.details = details if details is not None else {}


def error_response(request: Request, error: ApiError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "req_unknown")
    return JSONResponse(
        status_code=error.status_code,
        content={
            "request_id": request_id,
            "error": {
                "code": error.code,
                "message": error.message,
                "stage": error.stage,
                "retryable": error.retryable,
                "details": error.details,
            },
        },
    )


async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(request, error)


async def handle_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    return error_response(
        request,
        ApiError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="请求参数无效",
            details=error.errors(),
        ),
    )


async def handle_unexpected_error(request: Request, _: Exception) -> JSONResponse:
    return error_response(
        request,
        ApiError(
            status_code=500,
            code="INTERNAL_ERROR",
            message="服务内部错误",
            stage="internal",
        ),
    )
