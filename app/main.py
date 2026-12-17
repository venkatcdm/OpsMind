import logging

from fastapi import FastAPI

from app.config import get_settings
from app.deps import lifespan
from app.health import router as health_router
from app.middleware import RequestContextMiddleware
from app.routes import ingest as ingest_routes
from app.routes import ops as ops_routes
from app.routes import query as query_routes


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(message)s",
    )

    app = FastAPI(
        title="OpsMind",
        description="AIOps incident copilot — RAG over runbooks",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health_router)
    app.include_router(ingest_routes.router)
    app.include_router(query_routes.router)
    app.include_router(ops_routes.router)
    return app


app = create_app()


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        reload=False,
    )


if __name__ == "__main__":
    main()