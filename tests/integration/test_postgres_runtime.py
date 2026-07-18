"""Opt-in target-dialect migration and idempotency checks used by CI."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from revenue_manager.adapters.persistence import Database, SQLAlchemyRunRepository
from revenue_manager.application.models import OptimizationRequest, RunRecord, RunStatus
from revenue_manager.application.run_service import fingerprint_request

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_postgres_migration_head_and_concurrent_idempotency(
    optimization_request: OptimizationRequest,
) -> None:
    database_url = os.getenv("TEST_POSTGRES_URL", "").strip()
    if not database_url:
        pytest.skip("TEST_POSTGRES_URL is required for the target-dialect integration test")

    database = Database(database_url)
    try:
        await database.healthcheck()
        await database.migration_healthcheck()
        repository = SQLAlchemyRunRepository(database.session_factory)
        now = datetime.now(UTC)
        key = f"postgres-race-{uuid4()}"

        def record() -> RunRecord:
            return RunRecord(
                run_id=uuid4(),
                request=optimization_request,
                status=RunStatus.PENDING,
                idempotency_key=key,
                created_at=now,
                updated_at=now,
            )

        request_hash = fingerprint_request(optimization_request)
        first, second = await asyncio.gather(
            repository.create_idempotent(record(), idempotency_key=key, request_hash=request_hash),
            repository.create_idempotent(record(), idempotency_key=key, request_hash=request_hash),
        )

        assert sorted((first[1], second[1])) == [False, True]
        assert first[0].run_id == second[0].run_id
    finally:
        await database.dispose()
