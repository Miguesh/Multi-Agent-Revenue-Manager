"""REST resources for optimization runs and service operations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response

from revenue_manager.application.agent_catalog import AGENT_DECLARATIONS
from revenue_manager.application.models import OptimizationRequest, OptimizationResult, RunRecord
from revenue_manager.application.ports import RunServicePort
from revenue_manager.application.run_service import (
    IdempotencyConflictError,
    RunNotFoundError,
    RunQueueFullError,
    RunStateConflictError,
    ServiceShuttingDownError,
)
from revenue_manager.config import Settings
from revenue_manager.interfaces.api.auth import (
    Principal,
    authenticate_tenant,
    authorize_tenant,
    can_access_tenant,
)
from revenue_manager.interfaces.api.dependencies import (
    ContainerContract,
    get_api_settings,
    get_container,
    get_run_service,
)
from revenue_manager.interfaces.api.errors import ApiProblemError
from revenue_manager.interfaces.api.schemas import (
    AgentCatalog,
    AgentDescriptor,
    ApprovalRequest,
    HealthResponse,
    ReadinessResponse,
    RunSubmission,
)
from revenue_manager.logging import bind_correlation_context, get_logger

logger = get_logger(__name__)

api_router = APIRouter()
operational_router = APIRouter()

_AGENTS = [
    AgentDescriptor(
        name=declaration.name.value,
        responsibility=declaration.responsibility,
        memory_scope=declaration.memory_scope,
        tools=sorted(declaration.supported_tools),
        output_schema=declaration.output_model.__name__,
    )
    for declaration in AGENT_DECLARATIONS
]


@api_router.post("/optimizations", response_model=RunSubmission, status_code=202)
async def create_optimization(
    payload: OptimizationRequest,
    response: Response,
    run_service: Annotated[RunServicePort, Depends(get_run_service)],
    settings: Annotated[Settings, Depends(get_api_settings)],
    principal: Annotated[Principal, Depends(authenticate_tenant)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunSubmission:
    authorize_tenant(principal, payload.tenant_id)
    key = _validate_idempotency_key(idempotency_key, settings)
    try:
        record, created = await run_service.submit(payload, idempotency_key=key)
    except IdempotencyConflictError as error:
        raise ApiProblemError(
            status=409,
            title="Idempotency conflict",
            detail="The idempotency key was already used with a different request.",
            problem_type="urn:revenue-manager:problem:idempotency-conflict",
        ) from error
    except ServiceShuttingDownError as error:
        raise ApiProblemError(
            status=503,
            title="Service shutting down",
            detail="The service is not accepting new optimization runs.",
            problem_type="urn:revenue-manager:problem:shutting-down",
        ) from error
    except RunQueueFullError as error:
        raise ApiProblemError(
            status=429,
            title="Run queue full",
            detail="The bounded optimization queue is full; retry with the same idempotency key.",
            problem_type="urn:revenue-manager:problem:run-queue-full",
            headers={"Retry-After": "1"},
        ) from error

    run_id = str(record.run_id)
    bind_correlation_context(run_id=run_id)
    response.headers["Location"] = f"{settings.api_prefix}/optimizations/{run_id}"
    if not created:
        response.headers["Idempotency-Replayed"] = "true"
    return RunSubmission(
        run_id=run_id,
        status=record.status,
        created=created,
        links={
            "self": f"{settings.api_prefix}/optimizations/{run_id}",
            "result": f"{settings.api_prefix}/optimizations/{run_id}/result",
        },
    )


@api_router.get("/optimizations/{run_id}", response_model=RunRecord)
async def get_optimization(
    run_id: str,
    run_service: Annotated[RunServicePort, Depends(get_run_service)],
    principal: Annotated[Principal, Depends(authenticate_tenant)],
) -> RunRecord:
    bind_correlation_context(run_id=run_id)
    return await _get_run(run_service, run_id, principal)


@api_router.get("/optimizations/{run_id}/result", response_model=OptimizationResult)
async def get_optimization_result(
    run_id: str,
    run_service: Annotated[RunServicePort, Depends(get_run_service)],
    principal: Annotated[Principal, Depends(authenticate_tenant)],
) -> OptimizationResult:
    bind_correlation_context(run_id=run_id)
    record = await _get_run(run_service, run_id, principal)
    if record.result is None:
        raise ApiProblemError(
            status=409,
            title="Result not available",
            detail=(
                f"The optimization result is not available while the run is {record.status.value}."
            ),
            problem_type="urn:revenue-manager:problem:result-not-ready",
            extensions={"run_id": run_id, "run_status": record.status.value},
        )
    return record.result


@api_router.post("/optimizations/{run_id}/cancel", response_model=RunRecord)
async def cancel_optimization(
    run_id: str,
    run_service: Annotated[RunServicePort, Depends(get_run_service)],
    principal: Annotated[Principal, Depends(authenticate_tenant)],
) -> RunRecord:
    bind_correlation_context(run_id=run_id)
    try:
        await _get_run(run_service, run_id, principal)
        return await run_service.cancel(run_id)
    except RunNotFoundError as error:
        raise _not_found(run_id) from error
    except RunStateConflictError as error:
        raise _state_conflict(error) from error


@api_router.post("/optimizations/{run_id}/approve", response_model=RunRecord)
async def approve_optimization(
    run_id: str,
    run_service: Annotated[RunServicePort, Depends(get_run_service)],
    principal: Annotated[Principal, Depends(authenticate_tenant)],
    approval: ApprovalRequest | None = None,
) -> RunRecord:
    bind_correlation_context(run_id=run_id)
    try:
        await _get_run(run_service, run_id, principal)
        return await run_service.approve(
            run_id,
            approved_by=principal.subject,
            note=approval.note if approval else None,
        )
    except RunNotFoundError as error:
        raise _not_found(run_id) from error
    except RunStateConflictError as error:
        raise _state_conflict(error) from error


@api_router.get("/agents", response_model=AgentCatalog)
async def list_agents(
    _principal: Annotated[Principal, Depends(authenticate_tenant)],
) -> AgentCatalog:
    return AgentCatalog(agents=_AGENTS)


@operational_router.get("/health/live", response_model=HealthResponse)
async def liveness(
    settings: Annotated[Settings, Depends(get_api_settings)],
) -> HealthResponse:
    return HealthResponse(
        status="alive",
        service=settings.app_name,
        version=settings.app_version,
        timestamp=datetime.now(UTC),
    )


@operational_router.get("/health/ready", response_model=ReadinessResponse)
async def readiness(
    response: Response,
    container: Annotated[ContainerContract, Depends(get_container)],
) -> ReadinessResponse:
    checks: dict[str, str] = {}
    try:
        await container.database.healthcheck()
        if not container.settings.auto_create_schema:
            await container.database.migration_healthcheck()
        checks["database"] = "ready"
    except Exception:
        logger.exception("readiness.database_failed")
        checks["database"] = "not_ready"

    checks["openai"] = "ready" if container.model.is_configured else "not_configured"
    ready = checks["database"] == "ready"
    if not ready:
        response.status_code = 503
    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        service=container.settings.app_name,
        version=container.settings.app_version,
        timestamp=datetime.now(UTC),
        checks=checks,
    )


@operational_router.get("/metrics", include_in_schema=False)
async def metrics(container: Annotated[ContainerContract, Depends(get_container)]) -> Response:
    if not container.settings.metrics_enabled:
        raise ApiProblemError(
            status=404,
            title="Not found",
            detail="Metrics are disabled.",
            problem_type="urn:revenue-manager:problem:not-found",
        )
    return container.metrics.response()


async def _get_run(run_service: RunServicePort, run_id: str, principal: Principal) -> RunRecord:
    try:
        record = await run_service.get(run_id)
    except RunNotFoundError as error:
        raise _not_found(run_id) from error
    if not can_access_tenant(principal, record.request.tenant_id):
        raise _not_found(run_id)
    return record


def _validate_idempotency_key(value: str | None, settings: Settings) -> str | None:
    if value is None:
        return None
    key = value.strip()
    if not key or len(key) > settings.idempotency_key_max_length:
        raise ApiProblemError(
            status=400,
            title="Invalid idempotency key",
            detail=(
                "Idempotency-Key must be non-empty and no longer than "
                f"{settings.idempotency_key_max_length} characters."
            ),
            problem_type="urn:revenue-manager:problem:invalid-idempotency-key",
        )
    return key


def _not_found(run_id: str) -> ApiProblemError:
    return ApiProblemError(
        status=404,
        title="Optimization run not found",
        detail=f"No optimization run exists with ID {run_id}.",
        problem_type="urn:revenue-manager:problem:run-not-found",
        extensions={"run_id": run_id},
    )


def _state_conflict(error: RunStateConflictError) -> ApiProblemError:
    return ApiProblemError(
        status=409,
        title="Invalid run state",
        detail=str(error),
        problem_type="urn:revenue-manager:problem:invalid-run-state",
        extensions={"run_id": error.run_id, "run_status": error.status.value},
    )
