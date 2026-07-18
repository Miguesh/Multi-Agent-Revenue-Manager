"""FastAPI application factory and executable entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from revenue_manager.bootstrap import Container, build_container
from revenue_manager.config import Settings, get_settings
from revenue_manager.interfaces.api import api_router, operational_router
from revenue_manager.interfaces.api.errors import register_error_handlers
from revenue_manager.interfaces.api.middleware import RequestContextMiddleware
from revenue_manager.logging import configure_logging


def create_app(
    settings: Settings | None = None,
    *,
    container: Container | None = None,
) -> FastAPI:
    """Create an app; injected containers keep integration tests network-free."""

    resolved = settings or get_settings()
    configure_logging(resolved)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        active = container or build_container(resolved)
        application.state.container = active
        await active.start()
        try:
            yield
        finally:
            await active.close()

    docs_url = "/docs" if resolved.docs_enabled else None
    openapi_url = "/openapi.json" if resolved.docs_enabled else None
    application = FastAPI(
        title=resolved.app_name,
        version=resolved.app_version,
        docs_url=docs_url,
        redoc_url=None,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=resolved.trusted_hosts,
    )
    if resolved.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=resolved.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=[
                "Content-Type",
                "Idempotency-Key",
                "X-API-Key",
                "X-Request-ID",
                "X-Tenant-ID",
            ],
        )
    register_error_handlers(application)
    application.include_router(operational_router)
    application.include_router(api_router, prefix=resolved.api_prefix)
    return application


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "revenue_manager.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_config=None,
    )


if __name__ == "__main__":
    run()
