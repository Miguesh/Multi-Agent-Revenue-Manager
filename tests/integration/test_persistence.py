"""Persistence adapter integration tests against an isolated SQLite database."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from revenue_manager.adapters.persistence import (
    Database,
    SQLAlchemyMemoryStore,
    SQLAlchemyRunRepository,
)
from revenue_manager.adapters.persistence.models import RunRow
from revenue_manager.adapters.persistence.repository import RunAlreadyExistsError
from revenue_manager.application.models import (
    MemoryRecord,
    OptimizationRequest,
    RunRecord,
    RunStatus,
)
from revenue_manager.application.run_service import (
    ConcurrentRunUpdateError,
    IdempotencyConflictError,
    fingerprint_request,
)
from revenue_manager.orchestration import RevenueOptimizationWorkflow

pytestmark = pytest.mark.integration


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    """Provide a fresh database whose engine is always disposed."""

    database_path = (tmp_path / "persistence-tests.db").as_posix()
    instance = Database(f"sqlite+aiosqlite:///{database_path}")
    await instance.start(create_schema=True)
    try:
        yield instance
    finally:
        await instance.dispose()


def _record(
    request: OptimizationRequest,
    *,
    status: RunStatus = RunStatus.PENDING,
    run_id: UUID | None = None,
    created_at: datetime | None = None,
    idempotency_key: str | None = None,
) -> RunRecord:
    now = created_at or datetime.now(UTC)
    return RunRecord(
        run_id=run_id or uuid4(),
        request=request,
        status=status,
        idempotency_key=idempotency_key,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_database_lifecycle_and_transaction(database: Database) -> None:
    await database.healthcheck()

    async with database.transaction() as session:
        count = await session.scalar(select(func.count()).select_from(RunRow))

    assert count == 0


@pytest.mark.asyncio
async def test_run_repository_round_trips_result_and_audit_fields(
    database: Database,
    optimization_request: OptimizationRequest,
) -> None:
    repository = SQLAlchemyRunRepository(database.session_factory)
    pending = _record(optimization_request, idempotency_key="audit-key")
    await repository.create(pending)

    result = await RevenueOptimizationWorkflow().execute(
        optimization_request,
        str(pending.run_id),
    )
    approved_at = datetime.now(UTC)
    approved = pending.model_copy(
        update={
            "revision": pending.revision + 1,
            "status": RunStatus.APPROVED,
            "result": result,
            "approved_at": approved_at,
            "approved_by": "pricing-analyst@example.test",
            "approval_note": "Approved after margin review.",
            "updated_at": approved_at,
        }
    )
    await repository.save(approved)

    restored = await repository.get(str(pending.run_id))
    assert restored is not None
    assert restored == approved
    assert restored.result is not None
    assert restored.result.pricing_recommendation.recommended_price == (
        result.pricing_recommendation.recommended_price
    )
    assert restored.approved_at is not None
    assert restored.approved_at.tzinfo is not None

    async with database.session_factory() as session:
        row = await session.get(RunRow, str(pending.run_id))
    assert row is not None
    assert row.version == 2

    stale_update = pending.model_copy(
        update={
            "revision": pending.revision + 1,
            "status": RunStatus.CANCELED,
            "updated_at": datetime.now(UTC),
        }
    )
    with pytest.raises(ConcurrentRunUpdateError):
        await repository.save(stale_update)


@pytest.mark.asyncio
async def test_run_repository_recovery_cancellation_and_upsert_paths(
    database: Database,
    optimization_request: OptimizationRequest,
) -> None:
    repository = SQLAlchemyRunRepository(database.session_factory)
    now = datetime.now(UTC)
    pending = _record(optimization_request, created_at=now - timedelta(minutes=3))
    running = _record(
        optimization_request,
        status=RunStatus.RUNNING,
        created_at=now - timedelta(minutes=2),
    )
    succeeded = _record(
        optimization_request,
        status=RunStatus.SUCCEEDED,
        created_at=now - timedelta(minutes=1),
    )
    for record in (pending, running, succeeded):
        await repository.create(record)

    recoverable = await repository.list_recoverable()
    assert [record.run_id for record in recoverable] == [pending.run_id, running.run_id]
    assert await repository.list_by_status([]) == []
    assert [record.run_id for record in await repository.list_by_status(["succeeded"])] == [
        succeeded.run_id
    ]

    assert await repository.request_cancellation(
        str(running.run_id), expected_revision=running.revision
    )
    assert await repository.is_cancellation_requested(str(running.run_id))
    assert not await repository.request_cancellation(
        str(running.run_id), expected_revision=running.revision + 1
    )
    assert not await repository.request_cancellation(str(uuid4()), expected_revision=1)
    assert not await repository.is_cancellation_requested(str(uuid4()))

    inserted_by_save = _record(optimization_request, status=RunStatus.FAILED)
    await repository.save(inserted_by_save)
    assert await repository.get(str(inserted_by_save.run_id)) == inserted_by_save

    with pytest.raises(RunAlreadyExistsError):
        await repository.create(pending)


@pytest.mark.asyncio
async def test_run_repository_cas_is_atomic_across_concurrent_writers(
    database: Database,
    optimization_request: OptimizationRequest,
) -> None:
    repository = SQLAlchemyRunRepository(database.session_factory)
    pending = _record(optimization_request)
    await repository.create(pending)
    running = pending.model_copy(
        update={
            "revision": 2,
            "status": RunStatus.RUNNING,
            "updated_at": datetime.now(UTC),
        }
    )
    canceled = pending.model_copy(
        update={
            "revision": 2,
            "status": RunStatus.CANCELED,
            "updated_at": datetime.now(UTC),
        }
    )

    async def persist(candidate: RunRecord) -> str:
        try:
            await repository.save(candidate)
        except ConcurrentRunUpdateError:
            return "conflict"
        return "saved"

    outcomes = await asyncio.gather(persist(running), persist(canceled))
    restored = await repository.get(str(pending.run_id))

    assert sorted(outcomes) == ["conflict", "saved"]
    assert restored is not None
    assert restored.revision == 2
    assert restored.status in {RunStatus.RUNNING, RunStatus.CANCELED}


@pytest.mark.asyncio
async def test_approval_and_cancellation_cannot_both_commit(
    database: Database,
    optimization_request: OptimizationRequest,
) -> None:
    repository = SQLAlchemyRunRepository(database.session_factory)
    awaiting = _record(optimization_request, status=RunStatus.AWAITING_APPROVAL)
    await repository.create(awaiting)
    approved = awaiting.model_copy(
        update={
            "revision": 2,
            "status": RunStatus.APPROVED,
            "approved_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
    )

    async def approve() -> str:
        try:
            await repository.save(approved)
        except ConcurrentRunUpdateError:
            return "conflict"
        return "approved"

    approval_outcome, cancellation_outcome = await asyncio.gather(
        approve(),
        repository.request_cancellation(str(awaiting.run_id), expected_revision=awaiting.revision),
    )
    restored = await repository.get(str(awaiting.run_id))
    async with database.session_factory() as session:
        row = await session.get(RunRow, str(awaiting.run_id))

    assert restored is not None
    assert row is not None
    assert (approval_outcome, cancellation_outcome) in {
        ("approved", False),
        ("conflict", True),
    }
    assert not (restored.status is RunStatus.APPROVED and row.cancellation_requested)


@pytest.mark.asyncio
async def test_idempotency_is_replayed_per_tenant_and_rejects_changed_payloads(
    database: Database,
    optimization_request: OptimizationRequest,
) -> None:
    repository = SQLAlchemyRunRepository(database.session_factory)
    key = "checkout-price-review-42"
    request_hash = fingerprint_request(optimization_request)
    original = _record(optimization_request, idempotency_key=key)

    persisted, created = await repository.create_idempotent(
        original,
        idempotency_key=key,
        request_hash=request_hash,
    )
    replay, replay_created = await repository.create_idempotent(
        _record(optimization_request, idempotency_key=key),
        idempotency_key=key,
        request_hash=request_hash,
    )

    assert created
    assert persisted.run_id == original.run_id
    assert not replay_created
    assert replay.run_id == original.run_id

    changed_request = optimization_request.model_copy(update={"metadata": {"campaign": "new"}})
    with pytest.raises(IdempotencyConflictError):
        await repository.create_idempotent(
            _record(changed_request, idempotency_key=key),
            idempotency_key=key,
            request_hash=fingerprint_request(changed_request),
        )

    other_tenant_request = optimization_request.model_copy(update={"tenant_id": "tenant-other"})
    other_tenant, other_created = await repository.create_idempotent(
        _record(other_tenant_request, idempotency_key=key),
        idempotency_key=key,
        request_hash=fingerprint_request(other_tenant_request),
    )
    assert other_created
    assert other_tenant.request.tenant_id == "tenant-other"

    unkeyed, unkeyed_created = await repository.create_idempotent(
        _record(optimization_request),
        idempotency_key=None,
        request_hash=request_hash,
    )
    assert unkeyed_created
    assert unkeyed.idempotency_key is None


@pytest.mark.asyncio
async def test_memory_store_isolates_namespaces_filters_and_updates_latest_record(
    database: Database,
) -> None:
    memory = SQLAlchemyMemoryStore(database.session_factory)
    now = datetime.now(UTC)
    tenant_a = "tenant-a:sku-coffee-1kg:demand_analysis"
    tenant_b = "tenant-b:sku-coffee-1kg:demand_analysis"
    first = MemoryRecord(
        namespace=tenant_a,
        key="run-1:demand_analysis",
        content="coffee demand is stable",
        metadata={"status": "success"},
        created_at=now - timedelta(minutes=2),
    )
    second = MemoryRecord(
        namespace=tenant_a,
        key="run-2:demand_analysis",
        content="coffee demand increased",
        metadata={"status": "partial"},
        created_at=now - timedelta(minutes=1),
    )
    isolated = MemoryRecord(
        namespace=tenant_b,
        key="run-3:demand_analysis",
        content="coffee demand is tenant-private",
        created_at=now,
    )
    for record in (first, second, isolated):
        await memory.remember(record)

    recalled = await memory.recall(namespace=tenant_a, query="coffee", limit=10)
    assert [record.key for record in recalled] == [second.key, first.key]
    assert all(record.namespace == tenant_a for record in recalled)
    assert all(record.created_at.tzinfo is not None for record in recalled)

    latest = await memory.recall(namespace=tenant_a, query="", limit=1)
    assert [record.key for record in latest] == [second.key]
    assert await memory.recall(namespace=tenant_a, query="missing phrase", limit=10) == []
    assert await memory.recall(namespace=tenant_a, query="", limit=0) == []

    updated = first.model_copy(
        update={
            "content": "coffee demand updated with latest evidence",
            "metadata": {"status": "success", "revision": 2},
            "created_at": now + timedelta(minutes=1),
        }
    )
    await memory.remember(updated)
    after_update = await memory.recall(namespace=tenant_a, query="coffee", limit=10)

    assert [record.key for record in after_update] == [first.key, second.key]
    assert after_update[0].content == updated.content
    assert after_update[0].metadata["revision"] == 2
    assert len(after_update) == 2
