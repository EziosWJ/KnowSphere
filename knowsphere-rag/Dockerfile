FROM ghcr.io/astral-sh/uv:0.6.3-python3.12-bookworm AS builder

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev

COPY alembic.ini ./
COPY alembic ./alembic
COPY configs ./configs
COPY src ./src

FROM python:3.12.10-slim-bookworm

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1

COPY --from=builder /app /app

EXPOSE 8100
CMD ["uvicorn", "knowsphere_rag.main:app", "--host", "0.0.0.0", "--port", "8100"]
