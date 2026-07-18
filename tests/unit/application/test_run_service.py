"""Unit tests for durable optimization-run lifecycle coordination."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from revenue_manager.application.models import (
    OptimizationRequest,
    OptimizationResult,
    OptimizationStatus,
    RunRecord,
    RunStatus,
)
from revenue_manager.application.run_service import (
    ConcurrentRunUpdateError,
    IdempotencyConflictError,
    RunNotFoundError,
    RunQueueFullError,
    RunService,
    RunStateConflictError,
    ServiceShuttingDownError,
    fingerprint_request,
)
from revenue_manager.orchestration import RevenueOptimizationWorkflow


class InMemoryRunRepository:
    """Deterministic repository fake for application-layer lifecycle tests."""

    def __init__(self) -> None:
        self.records: dict[str, RunRecord] = {}
        self.idempotency: dict[tuple[str, str], tuple[str, str]] = {}
        self.cancellations: set[str] = set()
        self.saved_statuses: list[tuple[str, RunStatus]] = []

    async def create(self, record: RunRecord) -> None:
        self.records[str(record.run_id)] = record

    async def create_idempotent(
        self,
        record: RunRecord,
        *,
        idempotency_key: str | None,
        request_hash: str,
    ) -> tuple[RunRecord, bool]:
        if idempotency_key is not None:
            scope = (record.request.tenant_id, idempotency_key)
            existing = self.idempotency.get(scope)
            if existing is not None:
                run_id, existing_hash = existing
                if existing_hash != request_hash:
                    raise IdempotencyConflictError(idempotency_key)
                return self.records[run_id], False
            self.idempotency[scope] = (str(record.run_id), request_hash)
        self.records[str(record.run_id)] = record
        return record, True

    async def get(self, run_id: str) -> RunRecord | None:
        return self.records.get(run_id)

    async def get_by_idempotency_key(
        self, tenant_id: str, key: str
    ) -> tuple[RunRecord, str] | None:
        existing = self.idempotency.get((tenant_id, key))
        if existing is None:
            return None
        run_id, request_hash = existing
        return self.records[run_id], request_hash

    async def save(self, record: RunRecord) -> None:
        run_id = str(record.run_id)
        current = self.records.get(run_id)
        if current is not None and (
            record.revision <= 1 or current.revision != record.revision - 1
        ):
            raise ConcurrentRunUpdateError(run_id)
        if run_id in self.cancellations and record.status is not RunStatus.CANCELED:
            raise ConcurrentRunUpdateError(run_id)
        self.records[run_id] = record
        self.saved_statuses.append((run_id, record.status))

    async def list_recoverable(self, *, limit: int = 100) -> list[RunRecord]:
        records = sorted(
            (
                record
                for record in self.records.values()
                if record.status in {RunStatus.PENDING, RunStatus.RUNNING}
            ),
            key=lambda record: record.created_at,
        )
        return records[:limit]

    async def request_cancellation(self, run_id: str, *, expected_revision: int) -> bool:
        record = self.records.get(run_id)
        if (
            record is None
            or record.revision != expected_revision
            or run_id in self.cancellations
            or record.status
            not in {RunStatus.PENDING, RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL}
        ):
            return False
        self.cancellations.add(run_id)
        self.records[run_id] = record.model_copy(
            update={
                "revision": record.revision + 1,
                "updated_at": datetime.now(UTC),
            }
        )
        return True

    async def is_cancellation_requested(self, run_id: str) -> bool:
        return run_id in self.cancellations


class CompletionRaceRepository(InMemoryRunRepository):
    """Inject cancellation after the final intent check but before completion CAS."""

    def __init__(self) -> None:
        super().__init__()
        self.injected = False

    async def save(self, record: RunRecord) -> None:
        if record.status is RunStatus.AWAITING_APPROVAL and not self.injected:
            self.injected = True
            current = self.records[str(record.run_id)]
            recorded = await self.request_cancellation(
                str(record.run_id), expected_revision=current.revision
            )
            assert recorded
        await super().save(record)


class ApprovalRaceRepository(InMemoryRunRepository):
    """Inject cancellation after approval's intent check but before its save."""

    def __init__(self) -> None:
        super().__init__()
        self.injected = False

    async def save(self, record: RunRecord) -> None:
        if record.status is RunStatus.APPROVED and not self.injected:
            self.injected = True
            current = self.records[str(record.run_id)]
            recorded = await self.request_cancellation(
                str(record.run_id), expected_revision=current.revision
            )
            assert recorded
        await super().save(record)


class CancellationTransitionRepository(InMemoryRunRepository):
    """Make the first cancellation CAS lose to a still-cancellable transition."""

    def __init__(self) -> None:
        super().__init__()
        self.injected = False

    async def request_cancellation(self, run_id: str, *, expected_revision: int) -> bool:
        if not self.injected:
            self.injected = True
            current = self.records[run_id]
            assert current.revision == expected_revision
            self.records[run_id] = current.model_copy(
                update={
                    "revision": current.revision + 1,
                    "status": RunStatus.RUNNING,
                    "updated_at": datetime.now(UTC),
                }
            )
            return False
        return await super().request_cancellation(
            run_id,
            expected_revision=expected_revision,
        )


class CancellationConvergenceRaceRepository(InMemoryRunRepository):
    """Inject one stale cancellation write so convergence must retry its CAS."""

    def __init__(self) -> None:
        super().__init__()
        self.injected = False

    async def save(self, record: RunRecord) -> None:
        if record.status is RunStatus.CANCELED and not self.injected:
            self.injected = True
            current = self.records[str(record.run_id)]
            self.records[str(record.run_id)] = current.model_copy(
                update={
                    "revision": current.revision + 1,
                    "updated_at": datetime.now(UTC),
                }
            )
        await super().save(record)


class BlockingCreateRepository(InMemoryRunRepository):
    """Pause admission persistence so recovery can contend for the same capacity."""

    def __init__(self) -> None:
        super().__init__()
        self.create_started = asyncio.Event()
        self.allow_create = asyncio.Event()

    async def create_idempotent(
        self,
        record: RunRecord,
        *,
        idempotency_key: str | None,
        request_hash: str,
    ) -> tuple[RunRecord, bool]:
        self.create_started.set()
        await self.allow_create.wait()
        return await super().create_idempotent(
            record,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )


class BlockingRecoveryRepository(InMemoryRunRepository):
    """Hold recovery inside admission coordination for a shutdown race test."""

    def __init__(self) -> None:
        super().__init__()
        self.list_started = asyncio.Event()
        self.allow_list = asyncio.Event()

    async def list_recoverable(self, *, limit: int = 100) -> list[RunRecord]:
        self.list_started.set()
        await self.allow_list.wait()
        return await super().list_recoverable(limit=limit)


class RecoveryCancellationRaceRepository(InMemoryRunRepository):
    """Pause RUNNING recovery so cancellation can win its lifecycle CAS."""

    def __init__(self) -> None:
        super().__init__()
        self.recovery_save_started = asyncio.Event()
        self.allow_recovery_save = asyncio.Event()
        self.injected = False

    async def save(self, record: RunRecord) -> None:
        current = self.records.get(str(record.run_id))
        if (
            not self.injected
            and record.status is RunStatus.PENDING
            and current is not None
            and current.status is RunStatus.RUNNING
        ):
            self.injected = True
            self.recovery_save_started.set()
            await self.allow_recovery_save.wait()
        await super().save(record)


class WorkflowFake:
    """Controllable workflow fake backed by the deterministic real graph."""

    def __init__(
        self,
        *,
        result_status: OptimizationStatus | None = None,
        error: Exception | None = None,
        blocked: bool = False,
    ) -> None:
        self.result_status = result_status
        self.error = error
        self.blocked = blocked
        self.started = asyncio.Event()
        self.second_started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls: list[tuple[OptimizationRequest, str]] = []
        self._workflow = RevenueOptimizationWorkflow()

    async def execute(self, request: OptimizationRequest, run_id: str) -> OptimizationResult:
        self.calls.append((request, run_id))
        self.started.set()
        if len(self.calls) >= 2:
            self.second_started.set()
        if self.blocked:
            await self.release.wait()
        if self.error is not None:
            raise self.error
        result = await self._workflow.execute(request, run_id)
        if self.result_status is not None:
            result = result.model_copy(update={"status": self.result_status})
        return result


def _service(
    repository: InMemoryRunRepository,
    workflow: WorkflowFake,
    *,
    shutdown_grace_seconds: float = 0.05,
    max_concurrent_runs: int = 2,
    max_queued_runs: int = 10,
) -> RunService:
    return RunService(
        repository=repository,
        workflow=workflow,
        max_concurrent_runs=max_concurrent_runs,
        max_queued_runs=max_queued_runs,
        shutdown_grace_seconds=shutdown_grace_seconds,
    )


def _record(
    request: OptimizationRequest,
    status: RunStatus,
    *,
    minutes_ago: int = 0,
) -> RunRecord:
    now = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return RunRecord(
        run_id=uuid4(),
        request=request,
        status=status,
        created_at=now,
        updated_at=now,
    )


async def _wait_for_status(
    repository: InMemoryRunRepository,
    run_id: str,
    expected: set[RunStatus],
) -> RunRecord:
    async with asyncio.timeout(2):
        while True:
            record = repository.records[run_id]
            if record.status in expected:
                return record
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_submit_requires_approval_and_replays_idempotently(
    optimization_request: OptimizationRequest,
) -> None:
    request = optimization_request
    repository = InMemoryRunRepository()
    workflow = WorkflowFake()
    service = _service(repository, workflow)

    submitted, created = await service.submit(request, idempotency_key="stable-key")
    completed = await _wait_for_status(
        repository,
        str(submitted.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )
    replay, replay_created = await service.submit(request, idempotency_key="stable-key")

    assert created
    assert completed.result is not None
    assert not replay_created
    assert replay.run_id == submitted.run_id
    assert len(workflow.calls) == 1
    assert service.active_count == 0

    changed = request.model_copy(update={"metadata": {"campaign": "changed"}})
    with pytest.raises(IdempotencyConflictError):
        await service.submit(changed, idempotency_key="stable-key")

    await service.stop()


@pytest.mark.asyncio
async def test_approval_records_actor_and_is_idempotent(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    workflow = WorkflowFake()
    service = _service(repository, workflow)
    submitted, _ = await service.submit(optimization_request, idempotency_key=None)
    awaiting = await _wait_for_status(
        repository,
        str(submitted.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )

    approved = await service.approve(
        str(awaiting.run_id),
        approved_by="pricing-analyst@example.test",
        note="Margin and evidence reviewed.",
    )
    replay = await service.approve(str(awaiting.run_id), approved_by="different-actor")

    assert approved.status is RunStatus.APPROVED
    assert approved.approved_at is not None
    assert approved.approved_by == "pricing-analyst@example.test"
    assert approved.approval_note == "Margin and evidence reviewed."
    assert replay == approved

    with pytest.raises(RunStateConflictError, match="Cannot cancel"):
        await service.cancel(str(approved.run_id))


@pytest.mark.asyncio
async def test_approval_converges_an_existing_cancellation_intent(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    awaiting = _record(optimization_request, RunStatus.AWAITING_APPROVAL)
    await repository.create(awaiting)
    assert await repository.request_cancellation(
        str(awaiting.run_id), expected_revision=awaiting.revision
    )
    service = _service(repository, WorkflowFake())

    with pytest.raises(RunStateConflictError, match="while it is canceled"):
        await service.approve(str(awaiting.run_id), approved_by="tenant-api-key:tenant-demo")

    restored = await service.get(str(awaiting.run_id))
    assert restored.status is RunStatus.CANCELED
    assert restored.approved_at is None


@pytest.mark.asyncio
async def test_cancellation_wins_when_it_races_the_approval_save(
    optimization_request: OptimizationRequest,
) -> None:
    repository = ApprovalRaceRepository()
    awaiting = _record(optimization_request, RunStatus.AWAITING_APPROVAL)
    await repository.create(awaiting)
    service = _service(repository, WorkflowFake())

    with pytest.raises(RunStateConflictError, match="while it is canceled"):
        await service.approve(str(awaiting.run_id), approved_by="tenant-api-key:tenant-demo")

    restored = await service.get(str(awaiting.run_id))
    assert repository.injected
    assert restored.status is RunStatus.CANCELED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workflow", "expected_error"),
    [
        (WorkflowFake(result_status=OptimizationStatus.FAILED), None),
        (WorkflowFake(error=RuntimeError("provider unavailable")), "Workflow execution failed"),
    ],
)
async def test_failed_result_and_workflow_exception_fail_the_run(
    optimization_request: OptimizationRequest,
    workflow: WorkflowFake,
    expected_error: str | None,
) -> None:
    repository = InMemoryRunRepository()
    service = _service(repository, workflow)

    submitted, _ = await service.submit(optimization_request, idempotency_key=None)
    failed = await _wait_for_status(repository, str(submitted.run_id), {RunStatus.FAILED})

    assert failed.error == expected_error
    if expected_error is None:
        assert failed.result is not None
        assert failed.result.status is OptimizationStatus.FAILED
    else:
        assert failed.result is None


@pytest.mark.asyncio
async def test_cancel_interrupts_active_work_and_missing_runs_are_reported(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    workflow = WorkflowFake(blocked=True)
    service = _service(repository, workflow)

    with pytest.raises(RunNotFoundError):
        await service.get(str(uuid4()))

    submitted, _ = await service.submit(optimization_request, idempotency_key=None)
    await asyncio.wait_for(workflow.started.wait(), timeout=1)
    assert service.active_count == 1

    canceled = await service.cancel(str(submitted.run_id))
    await asyncio.sleep(0)

    assert canceled.status is RunStatus.CANCELED
    assert canceled.canceled_at is not None
    assert str(canceled.run_id) in repository.cancellations
    assert service.active_count == 0

    replay = await service.cancel(str(canceled.run_id))
    assert replay == canceled


@pytest.mark.asyncio
async def test_cancel_retries_across_a_cancellable_revision_change(
    optimization_request: OptimizationRequest,
) -> None:
    repository = CancellationTransitionRepository()
    pending = _record(optimization_request, RunStatus.PENDING)
    await repository.create(pending)
    service = _service(repository, WorkflowFake())

    canceled = await service.cancel(str(pending.run_id))

    assert repository.injected
    assert canceled.status is RunStatus.CANCELED
    assert canceled.revision == 4


@pytest.mark.asyncio
async def test_cancel_retries_during_final_intent_convergence(
    optimization_request: OptimizationRequest,
) -> None:
    repository = CancellationConvergenceRaceRepository()
    pending = _record(optimization_request, RunStatus.PENDING)
    await repository.create(pending)
    service = _service(repository, WorkflowFake())

    canceled = await service.cancel(str(pending.run_id))

    assert repository.injected
    assert canceled.status is RunStatus.CANCELED
    assert canceled.revision == 4


@pytest.mark.asyncio
async def test_cancellation_wins_the_completion_cas_race(
    optimization_request: OptimizationRequest,
) -> None:
    repository = CompletionRaceRepository()
    service = _service(repository, WorkflowFake())

    submitted, _ = await service.submit(optimization_request, idempotency_key=None)
    canceled = await _wait_for_status(
        repository,
        str(submitted.run_id),
        {RunStatus.CANCELED},
    )

    assert repository.injected
    assert canceled.error is None
    assert all(status is not RunStatus.FAILED for _, status in repository.saved_statuses)


@pytest.mark.asyncio
async def test_cancelled_task_backfills_the_next_durable_run(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    first = _record(optimization_request, RunStatus.PENDING, minutes_ago=2)
    second = _record(optimization_request, RunStatus.PENDING, minutes_ago=1)
    await repository.create(first)
    await repository.create(second)
    workflow = WorkflowFake(blocked=True)
    service = _service(
        repository,
        workflow,
        max_concurrent_runs=1,
        max_queued_runs=0,
    )

    await service.start()
    await asyncio.wait_for(workflow.started.wait(), timeout=1)
    canceled = await service.cancel(str(first.run_id))

    await asyncio.wait_for(workflow.second_started.wait(), timeout=1)

    assert canceled.status is RunStatus.CANCELED
    assert workflow.calls[1][1] == str(second.run_id)
    assert service.active_count == 1

    workflow.release.set()
    await _wait_for_status(
        repository,
        str(second.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )


@pytest.mark.asyncio
async def test_start_converges_recovered_cancellation_intent(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    pending = _record(optimization_request, RunStatus.PENDING, minutes_ago=2)
    interrupted = _record(optimization_request, RunStatus.RUNNING, minutes_ago=1)
    await repository.create(pending)
    await repository.create(interrupted)
    repository.cancellations.update({str(pending.run_id), str(interrupted.run_id)})
    workflow = WorkflowFake()
    service = _service(repository, workflow)

    await service.start()
    recovered_pending = await _wait_for_status(
        repository,
        str(pending.run_id),
        {RunStatus.CANCELED},
    )
    recovered_running = await _wait_for_status(
        repository,
        str(interrupted.run_id),
        {RunStatus.CANCELED},
    )

    assert recovered_pending.canceled_at is not None
    assert recovered_running.canceled_at is not None
    assert workflow.calls == []


@pytest.mark.asyncio
async def test_recovery_fetches_past_a_canceled_intent_page(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    canceled_first = _record(optimization_request, RunStatus.RUNNING, minutes_ago=2)
    pending_second = _record(optimization_request, RunStatus.PENDING, minutes_ago=1)
    await repository.create(canceled_first)
    await repository.create(pending_second)
    repository.cancellations.add(str(canceled_first.run_id))
    workflow = WorkflowFake()
    service = _service(
        repository,
        workflow,
        max_concurrent_runs=1,
        max_queued_runs=0,
    )

    await service.start()
    canceled = await _wait_for_status(
        repository,
        str(canceled_first.run_id),
        {RunStatus.CANCELED},
    )
    completed = await _wait_for_status(
        repository,
        str(pending_second.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )

    assert canceled.canceled_at is not None
    assert completed.result is not None
    assert [run_id for _, run_id in workflow.calls] == [str(pending_second.run_id)]


@pytest.mark.asyncio
async def test_recovery_refetches_after_cancellation_wins_its_cas(
    optimization_request: OptimizationRequest,
) -> None:
    repository = RecoveryCancellationRaceRepository()
    interrupted = _record(optimization_request, RunStatus.RUNNING, minutes_ago=2)
    pending = _record(optimization_request, RunStatus.PENDING, minutes_ago=1)
    await repository.create(interrupted)
    await repository.create(pending)
    workflow = WorkflowFake()
    service = _service(
        repository,
        workflow,
        max_concurrent_runs=1,
        max_queued_runs=0,
    )

    recovery_task = asyncio.create_task(service.start())
    await asyncio.wait_for(repository.recovery_save_started.wait(), timeout=1)
    canceled = await service.cancel(str(interrupted.run_id))
    repository.allow_recovery_save.set()
    await recovery_task
    completed = await _wait_for_status(
        repository,
        str(pending.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )

    assert canceled.status is RunStatus.CANCELED
    assert completed.result is not None
    assert [run_id for _, run_id in workflow.calls] == [str(pending.run_id)]


@pytest.mark.asyncio
async def test_start_requeues_pending_and_interrupted_running_records(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    pending = _record(optimization_request, RunStatus.PENDING, minutes_ago=2)
    interrupted = _record(optimization_request, RunStatus.RUNNING, minutes_ago=1)
    await repository.create(pending)
    await repository.create(interrupted)
    workflow = WorkflowFake()
    service = _service(repository, workflow)

    await service.start()
    await _wait_for_status(
        repository,
        str(pending.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )
    await _wait_for_status(
        repository,
        str(interrupted.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )

    assert (str(interrupted.run_id), RunStatus.PENDING) in repository.saved_statuses
    assert {run_id for _, run_id in workflow.calls} == {
        str(pending.run_id),
        str(interrupted.run_id),
    }


@pytest.mark.asyncio
async def test_stop_cancels_after_grace_and_rejects_new_submissions(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    workflow = WorkflowFake(blocked=True)
    service = _service(repository, workflow, shutdown_grace_seconds=0.001)
    submitted, _ = await service.submit(optimization_request, idempotency_key=None)
    await asyncio.wait_for(workflow.started.wait(), timeout=1)

    await service.stop()

    persisted = await service.get(str(submitted.run_id))
    assert persisted.status is RunStatus.RUNNING
    assert service.active_count == 0
    with pytest.raises(ServiceShuttingDownError):
        await service.submit(optimization_request, idempotency_key=None)


@pytest.mark.asyncio
async def test_bounded_admission_rejects_work_when_capacity_is_full(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    workflow = WorkflowFake(blocked=True)
    service = _service(
        repository,
        workflow,
        max_concurrent_runs=1,
        max_queued_runs=0,
    )

    submitted, _ = await service.submit(optimization_request, idempotency_key="first")
    await asyncio.wait_for(workflow.started.wait(), timeout=1)

    replay, replay_created = await service.submit(
        optimization_request,
        idempotency_key="first",
    )
    assert not replay_created
    assert replay.run_id == submitted.run_id

    with pytest.raises(RunQueueFullError):
        await service.submit(optimization_request, idempotency_key="second")

    workflow.release.set()
    await _wait_for_status(
        repository,
        str(submitted.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )


@pytest.mark.asyncio
async def test_submission_and_recovery_share_one_admission_boundary(
    optimization_request: OptimizationRequest,
) -> None:
    repository = BlockingCreateRepository()
    recovered = _record(optimization_request, RunStatus.PENDING, minutes_ago=1)
    await repository.create(recovered)
    workflow = WorkflowFake(blocked=True)
    service = _service(
        repository,
        workflow,
        max_concurrent_runs=1,
        max_queued_runs=0,
    )

    submit_task = asyncio.create_task(service.submit(optimization_request, idempotency_key=None))
    await asyncio.wait_for(repository.create_started.wait(), timeout=1)
    recovery_task = asyncio.create_task(service.start())
    await asyncio.sleep(0)

    repository.allow_create.set()
    submitted, _ = await submit_task
    await recovery_task
    await asyncio.wait_for(workflow.started.wait(), timeout=1)

    assert service.active_count == 1
    assert [run_id for _, run_id in workflow.calls] == [str(submitted.run_id)]
    assert repository.records[str(recovered.run_id)].status is RunStatus.PENDING

    workflow.release.set()
    await _wait_for_status(
        repository,
        str(recovered.run_id),
        {RunStatus.AWAITING_APPROVAL},
    )


@pytest.mark.asyncio
async def test_shutdown_wins_over_submission_waiting_for_admission(
    optimization_request: OptimizationRequest,
) -> None:
    repository = BlockingRecoveryRepository()
    service = _service(repository, WorkflowFake())
    recovery_task = asyncio.create_task(service.start())
    await asyncio.wait_for(repository.list_started.wait(), timeout=1)

    stop_task = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    submit_task = asyncio.create_task(service.submit(optimization_request, idempotency_key=None))
    repository.allow_list.set()

    await recovery_task
    await stop_task
    with pytest.raises(ServiceShuttingDownError):
        await submit_task
    assert repository.records == {}


@pytest.mark.asyncio
async def test_approve_rejects_non_approval_state(
    optimization_request: OptimizationRequest,
) -> None:
    repository = InMemoryRunRepository()
    pending = _record(optimization_request, RunStatus.PENDING)
    await repository.create(pending)
    service = _service(repository, WorkflowFake())

    with pytest.raises(RunStateConflictError, match="Cannot approve"):
        await service.approve(str(pending.run_id))


def test_fingerprint_ignores_transport_identity_but_changes_with_semantics(
    optimization_request: OptimizationRequest,
) -> None:
    shifted_identity = optimization_request.model_copy(
        update={
            "request_id": uuid4(),
            "requested_at": optimization_request.requested_at + timedelta(days=1),
        }
    )
    changed_metadata = optimization_request.model_copy(update={"metadata": {"campaign": "summer"}})

    original_fingerprint = fingerprint_request(optimization_request)
    assert fingerprint_request(shifted_identity) == original_fingerprint
    assert fingerprint_request(changed_metadata) != original_fingerprint
    assert len(original_fingerprint) == 64
    assert int(original_fingerprint, 16) >= 0
