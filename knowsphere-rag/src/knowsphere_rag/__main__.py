"""RAG API 的原生开发入口。"""

from __future__ import annotations

import uvicorn

from knowsphere_rag.bootstrap.config import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        "knowsphere_rag.main:app",
        host=settings.service.host,
        port=settings.service.port,
        reload=True,
    )


if __name__ == "__main__":
    main()
