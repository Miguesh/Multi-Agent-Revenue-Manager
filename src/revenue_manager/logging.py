"""Structured logging with secret redaction and correlation context."""

from __future__ import annotations

import logging
import logging.config
import re
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from typing import Any, cast

import structlog

from revenue_manager.config import Settings

_SENSITIVE_PARTS = (
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "password",
    "secret",
    "token",
)
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_KEY_VALUE_PATTERN = re.compile(r"(?i)(api[_-]?key|password|secret|token)(\s*[:=]\s*)([^\s,;]+)")
_REDACTED = "[REDACTED]"


def _is_sensitive(key: object) -> bool:
    normalized = str(key).casefold().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_PARTS)


def _redact_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _REDACTED if _is_sensitive(key) else _redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, str):
        value = _BEARER_PATTERN.sub(f"Bearer {_REDACTED}", value)
        return _KEY_VALUE_PATTERN.sub(rf"\1\2{_REDACTED}", value)
    return value


def redact_secrets(
    _logger: logging.Logger,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Structlog processor that recursively removes likely credentials."""

    return cast(MutableMapping[str, Any], _redact_value(event_dict))


def configure_logging(settings: Settings) -> None:
    """Configure stdlib and structlog through one consistent processor chain."""

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        redact_secrets,
    ]

    renderer: Any
    if settings.log_format == "json":
        renderer = structlog.processors.JSONRenderer(sort_keys=True)
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=False)

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.processors.format_exc_info,
            redact_secrets,
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(settings.log_level.upper())

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.format_exc_info,
            redact_secrets,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def bind_correlation_context(*, request_id: str | None = None, run_id: str | None = None) -> None:
    """Bind request/run identifiers to all logs in the current async context."""

    values = {
        key: value
        for key, value in {"request_id": request_id, "run_id": run_id}.items()
        if value is not None
    }
    if values:
        structlog.contextvars.bind_contextvars(**values)


def clear_correlation_context() -> None:
    structlog.contextvars.clear_contextvars()


@contextmanager
def correlation_context(
    *, request_id: str | None = None, run_id: str | None = None
) -> Iterator[None]:
    """Temporarily bind correlation identifiers and restore previous values."""

    tokens = structlog.contextvars.bind_contextvars(
        **{
            key: value
            for key, value in {"request_id": request_id, "run_id": run_id}.items()
            if value is not None
        }
    )
    try:
        yield
    finally:
        structlog.contextvars.reset_contextvars(**tokens)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
