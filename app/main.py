import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.deps import lifespan
from app.health import router as health_router
from app.middleware import RequestContextMiddleware
from app.routes import alerts as alerts_routes
from app.routes import conversations as conversations_routes
from app.routes import documents as documents_routes
from app.routes import evals as evals_routes
from app.routes import ingest as ingest_routes
from app.routes import ops as ops_routes
from app.routes import query as query_routes
from app.security import rate_limit, require_api_key
from ops.metrics import ERRORS

logger = logging.getLogger("opsmind")


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(message)s",
    )
    if not settings.api_key_set:
        logger.warning("OPSMIND_API_KEYS is empty: API authentication is OFF (local dev only)")

    app = FastAPI(
        title="OpsMind",
        description="Ask your documents — RAG with citations",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["X-API-Key", "Content-Type", "X-Request-ID"],
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        ERRORS.labels(path=request.url.path).inc()
        logger.exception("unhandled error request_id=%s", request_id)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
        )

    protected = [Depends(require_api_key), Depends(rate_limit)]
    # Probes and /metrics stay open for the orchestrator and Prometheus.
    app.include_router(health_router)
    app.include_router(ops_routes.router)
    app.include_router(ops_routes.protected_router, dependencies=protected)
    # Alertmanager cannot send an API key; the webhook checks its own bearer token instead.
    app.include_router(alerts_routes.router)
    app.include_router(alerts_routes.protected_router, dependencies=protected)
    app.include_router(ingest_routes.router, dependencies=protected)
    app.include_router(query_routes.router, dependencies=protected)
    app.include_router(documents_routes.router, dependencies=protected)
    app.include_router(conversations_routes.router, dependencies=protected)
    app.include_router(evals_routes.router, dependencies=protected)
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