"""HTTP request correlation, access logging, and metrics."""

from __future__ import annotations

import re
from time import monotonic
from uuid import uuid4

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from revenue_manager.logging import (
    bind_correlation_context,
    clear_correlation_context,
    get_logger,
)

logger = get_logger(__name__)
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if _REQUEST_ID.fullmatch(supplied) else str(uuid4())
        request.state.request_id = request_id

        clear_correlation_context()
        bind_correlation_context(request_id=request_id)
        started = monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            container = getattr(request.app.state, "container", None)
            api_prefix = getattr(getattr(container, "settings", None), "api_prefix", "/v1")
            if request.url.path.startswith(f"{api_prefix}/optimizations"):
                response.headers["Cache-Control"] = "private, no-store"
            return response
        finally:
            elapsed = monotonic() - started
            route_object = request.scope.get("route")
            route = getattr(route_object, "path", "__unmatched__")
            container = getattr(request.app.state, "container", None)
            metrics = getattr(container, "metrics", None)
            if container is not None and metrics is not None:
                metrics.observe_http(
                    method=request.method,
                    route=route,
                    status=status_code,
                    seconds=elapsed,
                )
                metrics.active_runs.set(container.run_service.active_count)
            logger.info(
                "http.request",
                method=request.method,
                route=route,
                status=status_code,
                duration_ms=round(elapsed * 1000, 2),
            )
            clear_correlation_context()
