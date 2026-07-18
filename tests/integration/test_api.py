"""End-to-end ASGI tests with real SQLite persistence and no external providers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr

from revenue_manager.application.models import OptimizationRequest
from revenue_manager.config import Settings
from revenue_manager.main import create_app


def _database_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def _tenant_headers(tenant_id: str, key: str) -> dict[str, str]:
    return {"X-Tenant-ID": tenant_id, "X-API-Key": key}


@pytest.fixture
def api_settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        docs_enabled=False,
        database_url=_database_url(tmp_path / "api.sqlite3"),
        auto_create_schema=True,
        auth_enabled=True,
        auth_api_keys={
            "tenant-demo": SecretStr("demo-secret"),
            "tenant-other": SecretStr("other-secret"),
        },
        agent_execution_mode="deterministic",
        trusted_hosts=["testserver"],
        log_level="CRITICAL",
        metrics_enabled=True,
        shutdown_grace_seconds=2,
    )


@pytest.fixture
async def api_client(api_settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(api_settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _wait_for_status(
    client: AsyncClient,
    run_id: str,
    expected: set[str],
    headers: dict[str, str],
) -> Response:
    latest: Response | None = None
    for _ in range(200):
        latest = await client.get(f"/v1/optimizations/{run_id}", headers=headers)
        assert latest.status_code == 200
        if latest.json()["status"] in expected:
            return latest
        await asyncio.sleep(0.01)
    pytest.fail(f"run did not reach {sorted(expected)}; latest={latest.json() if latest else None}")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_authenticated_optimization_lifecycle_and_idempotency(
    api_client: AsyncClient,
    optimization_request: OptimizationRequest,
) -> None:
    headers = {
        **_tenant_headers("tenant-demo", "demo-secret"),
        "Idempotency-Key": "pricing-run-2026-07-18",
        "X-Request-ID": "request-e2e-1",
    }
    payload = optimization_request.model_dump(mode="json")

    submitted = await api_client.post("/v1/optimizations", json=payload, headers=headers)

    assert submitted.status_code == 202
    assert submitted.headers["x-request-id"] == "request-e2e-1"
    assert submitted.headers["cache-control"] == "private, no-store"
    submission = submitted.json()
    run_id = submission["run_id"]
    assert submission["created"] is True
    assert submission["status"] == "pending"
    assert submitted.headers["location"] == f"/v1/optimizations/{run_id}"

    replayed = await api_client.post("/v1/optimizations", json=payload, headers=headers)
    assert replayed.status_code == 202
    assert replayed.json()["run_id"] == run_id
    assert replayed.json()["created"] is False
    assert replayed.headers["idempotency-replayed"] == "true"

    completed = await _wait_for_status(
        api_client,
        run_id,
        {"awaiting_approval"},
        _tenant_headers("tenant-demo", "demo-secret"),
    )
    record = completed.json()
    assert record["result"]["status"] == "success"
    assert record["result"]["pricing_recommendation"]["guardrails_passed"] is True
    assert record["result"]["executive_summary"]["guardrails_passed"] is True
    assert record["result"]["advisory_only"] is True
    assert record["result"]["human_approval_required"] is True

    result = await api_client.get(
        f"/v1/optimizations/{run_id}/result",
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert result.status_code == 200
    assert result.json()["run_id"] == run_id

    spoofed_actor = await api_client.post(
        f"/v1/optimizations/{run_id}/approve",
        json={"approved_by": "another-user@example.test"},
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert spoofed_actor.status_code == 422

    approved = await api_client.post(
        f"/v1/optimizations/{run_id}/approve",
        json={"note": "Approved after margin review."},
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert approved.status_code == 200
    approved_record = approved.json()
    assert approved_record["status"] == "approved"
    assert approved_record["approved_by"] == "tenant-api-key:tenant-demo"
    assert approved_record["approval_note"] == "Approved after margin review."
    assert approved_record["approved_at"] is not None

    repeated_approval = await api_client.post(
        f"/v1/optimizations/{run_id}/approve",
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert repeated_approval.status_code == 200
    assert repeated_approval.json()["approved_at"] == approved_record["approved_at"]

    hidden_from_other_tenant = await api_client.get(
        f"/v1/optimizations/{run_id}",
        headers=_tenant_headers("tenant-other", "other-secret"),
    )
    assert hidden_from_other_tenant.status_code == 404
    assert hidden_from_other_tenant.json()["type"].endswith("run-not-found")

    changed = optimization_request.model_copy(
        update={
            "product": optimization_request.product.model_copy(
                update={"current_price": Decimal("20.50")}
            )
        }
    )
    conflict = await api_client.post(
        "/v1/optimizations",
        json=changed.model_dump(mode="json"),
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["type"].endswith("idempotency-conflict")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_authentication_validation_and_state_errors_are_problem_details(
    api_client: AsyncClient,
    optimization_request: OptimizationRequest,
) -> None:
    missing_auth = await api_client.get("/v1/agents")
    assert missing_auth.status_code == 401
    assert missing_auth.headers["www-authenticate"] == "ApiKey"
    assert missing_auth.headers["content-type"].startswith("application/problem+json")
    assert missing_auth.json()["detail"] == "Valid tenant credentials are required."
    assert missing_auth.json()["request_id"]

    unknown_tenant = await api_client.get(
        "/v1/agents",
        headers=_tenant_headers("tenant-unknown", "wrong-secret"),
    )
    assert unknown_tenant.status_code == 401
    assert unknown_tenant.json()["detail"] == missing_auth.json()["detail"]

    payload = optimization_request.model_dump(mode="json")
    mismatch = await api_client.post(
        "/v1/optimizations",
        json=payload,
        headers=_tenant_headers("tenant-other", "other-secret"),
    )
    assert mismatch.status_code == 403
    assert mismatch.json()["type"].endswith("tenant-mismatch")

    invalid_payload = {**payload, "unexpected": "rejected"}
    validation = await api_client.post(
        "/v1/optimizations",
        json=invalid_payload,
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert validation.status_code == 422
    assert validation.json()["type"].endswith("validation-error")
    assert validation.json()["errors"]

    invalid_key = await api_client.post(
        "/v1/optimizations",
        json=payload,
        headers={
            **_tenant_headers("tenant-demo", "demo-secret"),
            "Idempotency-Key": "   ",
        },
    )
    assert invalid_key.status_code == 400
    assert invalid_key.json()["type"].endswith("invalid-idempotency-key")

    not_found = await api_client.get(
        "/v1/optimizations/not-a-run",
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert not_found.status_code == 404
    assert not_found.json()["run_id"] == "not-a-run"

    failed_request = optimization_request.model_copy(update={"demand_history": []})
    submitted = await api_client.post(
        "/v1/optimizations",
        json=failed_request.model_dump(mode="json"),
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    run_id = submitted.json()["run_id"]
    await _wait_for_status(
        api_client,
        run_id,
        {"failed"},
        _tenant_headers("tenant-demo", "demo-secret"),
    )
    invalid_approval = await api_client.post(
        f"/v1/optimizations/{run_id}/approve",
        headers=_tenant_headers("tenant-demo", "demo-secret"),
    )
    assert invalid_approval.status_code == 409
    assert invalid_approval.json()["type"].endswith("invalid-run-state")
    assert invalid_approval.json()["run_status"] == "failed"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_operational_endpoints_request_ids_and_metrics(api_client: AsyncClient) -> None:
    live = await api_client.get("/health/live", headers={"X-Request-ID": "health-check-1"})
    assert live.status_code == 200
    assert live.headers["x-request-id"] == "health-check-1"
    assert live.json()["status"] == "alive"

    generated_request_id = await api_client.get(
        "/health/live", headers={"X-Request-ID": "invalid request id"}
    )
    assert generated_request_id.status_code == 200
    assert generated_request_id.headers["x-request-id"] != "invalid request id"
    assert len(generated_request_id.headers["x-request-id"]) == 36

    ready = await api_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["checks"] == {"database": "ready", "openai": "not_configured"}

    metrics = await api_client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.headers["content-type"].startswith("text/plain")
    assert "revenue_manager_http_requests_total" in metrics.text
    assert 'route="/health/live"' in metrics.text

    docs_disabled = await api_client.get("/openapi.json")
    assert docs_disabled.status_code == 404
    assert docs_disabled.headers["content-type"].startswith("application/problem+json")

    unmatched_metrics = await api_client.get("/metrics")
    assert 'route="__unmatched__"' in unmatched_metrics.text
    assert "/openapi.json" not in unmatched_metrics.text


@pytest.mark.integration
@pytest.mark.asyncio
async def test_disabled_metrics_are_not_exposed(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        docs_enabled=False,
        database_url=_database_url(tmp_path / "metrics-disabled.sqlite3"),
        auto_create_schema=True,
        auth_enabled=False,
        trusted_hosts=["testserver"],
        metrics_enabled=False,
        log_level="CRITICAL",
    )
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/metrics")

    assert response.status_code == 404
    assert response.json()["type"].endswith("not-found")
