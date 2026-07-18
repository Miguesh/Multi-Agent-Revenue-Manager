"""Consistent RFC 9457-like error handling."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from revenue_manager.logging import get_logger

logger = get_logger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"


class ApiProblemError(Exception):
    def __init__(
        self,
        *,
        status: int,
        title: str,
        detail: str,
        problem_type: str,
        extensions: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.title = title
        self.detail = detail
        self.problem_type = problem_type
        self.extensions = extensions or {}
        self.headers = headers


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiProblemError, _api_problem_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unexpected_error_handler)


async def _api_problem_handler(request: Request, exc: ApiProblemError) -> JSONResponse:
    return _problem_response(
        request,
        status=exc.status,
        title=exc.title,
        detail=exc.detail,
        problem_type=exc.problem_type,
        extensions=exc.extensions,
        headers=exc.headers,
    )


async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _problem_response(
        request,
        status=422,
        title="Request validation failed",
        detail="The request did not satisfy the API contract.",
        problem_type="urn:revenue-manager:problem:validation-error",
        extensions={"errors": jsonable_encoder(exc.errors())},
    )


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else "The request could not be completed."
    return _problem_response(
        request,
        status=exc.status_code,
        title="HTTP error",
        detail=detail,
        problem_type=f"urn:revenue-manager:problem:http-{exc.status_code}",
        headers=exc.headers,
    )


async def _unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("http.unhandled_error", path=request.url.path, exc_info=exc)
    return _problem_response(
        request,
        status=500,
        title="Internal server error",
        detail="An unexpected error occurred.",
        problem_type="urn:revenue-manager:problem:internal-error",
    )


def _problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str,
    problem_type: str,
    extensions: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": problem_type,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None),
    }
    body.update(extensions or {})
    return JSONResponse(
        content=jsonable_encoder(body),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )
