"""FastAPI dependency accessors for the composition root."""

from __future__ import annotations

from typing import Protocol, cast

from fastapi import Request
from starlette.responses import Response

from revenue_manager.application.ports import RunServicePort
from revenue_manager.config import Settings


class HealthcheckPort(Protocol):
    async def healthcheck(self) -> None: ...

    async def migration_healthcheck(self) -> None: ...


class ModelStatusPort(Protocol):
    @property
    def is_configured(self) -> bool: ...


class MetricsPort(Protocol):
    def response(self) -> Response: ...


class ContainerContract(Protocol):
    settings: Settings
    database: HealthcheckPort
    model: ModelStatusPort
    run_service: RunServicePort
    metrics: MetricsPort


def get_container(request: Request) -> ContainerContract:
    return cast(ContainerContract, request.app.state.container)


def get_run_service(request: Request) -> RunServicePort:
    return get_container(request).run_service


def get_api_settings(request: Request) -> Settings:
    return get_container(request).settings
