"""Optimization-run use cases and durable background execution."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from typing import ClassVar
from uuid import uuid4

from pydantic import BaseModel

from revenue_manager.application.models import (
    OptimizationRequest,
    OptimizationResult,
    OptimizationStatus,
    RunRecord,
    RunStatus,
)
from revenue_manager.application.ports import RunRepository, WorkflowPort
from revenue_manager.domain.run_lifecycle import can_transition_run

logger = logging.getLogger(__name__)


class IdempotencyConflictError(RuntimeError):
    """An idempotency key was reused for a different request body."""


class ServiceShuttingDownError(RuntimeError):
    """New work cannot be accepted during graceful shutdown."""


class RunQueueFullError(RuntimeError):
    """The bounded process-local execution queue has no admission capacity."""


class RunNotFoundError(LookupError):
    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


class RunStateConflictError(RuntimeError):
    def __init__(self, run_id: str, status: RunStatus, action: str) -> None:
        super().__init__(f"Cannot {action} run {run_id} while it is {status.value}")
        self.run_id = run_id
        self.status = status
        self.action = action


class ConcurrentRunUpdateError(RuntimeError):
    """A durable run changed after it was read by the current use case."""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"Optimization run {run_id} was concurrently updated")
        self.run_id = run_id


class RunService:
    """Coordinate run lifecycle through repository and workflow ports.

    The process-local scheduler is safe for the current read-only/advisory
    workflow. Persisted pending/running records are replayed after restart, so
    execution is at-least-once and every agent/tool must remain idempotent.
    """

    _TERMINAL: ClassVar[frozenset[RunStatus]] = frozenset(
        {RunStatus.APPROVED, RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELED}
    )
    _CANCELLABLE: ClassVar[frozenset[RunStatus]] = frozenset(
        {RunStatus.PENDING, RunStatus.RUNNING, RunStatus.AWAITING_APPROVAL}
    )
    _CAS_RETRY_LIMIT: ClassVar[int] = 3

    def __init__(
        self,
        *,
        repository: RunRepository,
        workflow: WorkflowPort,
        max_concurrent_runs: int,
        max_queued_runs: int,
        shutdown_grace_seconds: float,
    ) -> None:
        self._repository = repository
        self._workflow = workflow
        self._semaphore = asyncio.Semaphore(max_concurrent_runs)
        self._max_scheduled_runs = max_concurrent_runs + max_queued_runs
        self._shutdown_grace_seconds = shutdown_grace_seconds
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._admission_lock = asyncio.Lock()
        self._stopping = False

    @property
    def active_count(self) -> int:
        return sum(not task.done() for task in self._tasks.values())

    async def start(self) -> None:
        """Recover queued or interrupted work after a process restart."""

        async with self._admission_lock:
            self._stopping = False
        await self._backfill_recoverable()

    async def stop(self) -> None:
        """Drain work, then cancel tasks that can be recovered on restart."""

        async with self._admission_lock:
            self._stopping = True
        tasks = [task for task in self._tasks.values() if not task.done()]
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=self._shutdown_grace_seconds)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
            logger.warning("Interrupted %d runs during shutdown", len(pending))

    async def submit(
        self,
        request: OptimizationRequest,
        *,
        idempotency_key: str | None,
    ) -> tuple[RunRecord, bool]:
        async with self._admission_lock:
            if self._stopping:
                raise ServiceShuttingDownError
            request_hash = fingerprint_request(request)
            if idempotency_key is not None:
                existing = await self._repository.get_by_idempotency_key(
                    request.tenant_id,
                    idempotency_key,
                )
                if existing is not None:
                    prior, prior_hash = existing
                    if prior_hash != request_hash:
                        raise IdempotencyConflictError(idempotency_key)
                    if (
                        prior.status is RunStatus.PENDING
                        and self.active_count < self._max_scheduled_runs
                    ):
                        self._schedule(prior)
                    return prior, False
            if self.active_count >= self._max_scheduled_runs:
                raise RunQueueFullError
            now = datetime.now(UTC)
            record = RunRecord(
                run_id=uuid4(),
                request=request,
                status=RunStatus.PENDING,
                idempotency_key=idempotency_key,
                created_at=now,
                updated_at=now,
            )
            persisted, created = await self._repository.create_idempotent(
                record,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            if created or persisted.status is RunStatus.PENDING:
                self._schedule(persisted)
        return persisted, created

    async def get(self, run_id: str) -> RunRecord:
        record = await self._repository.get(run_id)
        if record is None:
            raise RunNotFoundError(run_id)
        return record

    async def cancel(self, run_id: str) -> RunRecord:
        for _ in range(self._CAS_RETRY_LIMIT):
            record = await self.get(run_id)
            if record.status is RunStatus.CANCELED:
                return record
            if record.status not in self._CANCELLABLE:
                raise RunStateConflictError(run_id, record.status, "cancel")
            if await self._repository.is_cancellation_requested(run_id):
                break
            if await self._repository.request_cancellation(
                run_id,
                expected_revision=record.revision,
            ):
                break
        else:
            latest = await self.get(run_id)
            if latest.status is RunStatus.CANCELED:
                return latest
            raise RunStateConflictError(run_id, latest.status, "cancel")
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        record = await self.get(run_id)
        if record.status is RunStatus.CANCELED:
            return record
        if record.status in self._TERMINAL:
            raise RunStateConflictError(run_id, record.status, "cancel")
        await self._complete_cancellation(record)
        latest = await self.get(run_id)
        if latest.status is RunStatus.CANCELED:
            return latest
        raise RunStateConflictError(run_id, latest.status, "cancel")

    async def approve(
        self,
        run_id: str,
        *,
        approved_by: str | None = None,
        note: str | None = None,
    ) -> RunRecord:
        record = await self.get(run_id)
        if record.status is RunStatus.APPROVED:
            return record
        if record.status is not RunStatus.AWAITING_APPROVAL:
            raise RunStateConflictError(run_id, record.status, "approve")
        if await self._repository.is_cancellation_requested(run_id):
            await self._complete_cancellation(record)
            latest = await self.get(run_id)
            raise RunStateConflictError(run_id, latest.status, "approve")

        approved = self._transition(
            record,
            RunStatus.APPROVED,
            approved_at=datetime.now(UTC),
            approved_by=approved_by,
            approval_note=note,
        )
        try:
            await self._repository.save(approved)
        except ConcurrentRunUpdateError:
            latest = await self.get(run_id)
            if latest.status is RunStatus.APPROVED:
                return latest
            if await self._repository.is_cancellation_requested(run_id):
                await self._complete_cancellation(latest)
                latest = await self.get(run_id)
            raise RunStateConflictError(run_id, latest.status, "approve") from None
        logger.info("Optimization run %s approved", run_id)
        return approved

    def _schedule(self, record: RunRecord) -> bool:
        run_id = str(record.run_id)
        existing = self._tasks.get(run_id)
        if existing is not None and not existing.done():
            return False
        task = asyncio.create_task(self._execute(run_id), name=f"optimization-run:{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(partial(self._task_done, run_id))
        return True

    def _task_done(self, run_id: str, task: asyncio.Task[None]) -> None:
        self._tasks.pop(run_id, None)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error(
                "Optimization run %s task exited unexpectedly",
                run_id,
                exc_info=(type(error), error, error.__traceback__),
            )
        if not self._stopping:
            backfill = asyncio.create_task(
                self._backfill_recoverable(), name="optimization-run:backfill"
            )
            backfill.add_done_callback(self._backfill_done)

    @staticmethod
    def _backfill_done(task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error(
                "Optimization queue backfill failed",
                exc_info=(type(error), error, error.__traceback__),
            )

    async def _backfill_recoverable(self) -> None:
        """Fill bounded local capacity from durable pending/interrupted rows."""

        async with self._admission_lock:
            if self._stopping:
                return
            scheduled = 0
            while self.active_count < self._max_scheduled_runs:
                recovered = await self._repository.list_recoverable(limit=self._max_scheduled_runs)
                if not recovered:
                    break
                made_progress = False
                for record in recovered:
                    if self.active_count >= self._max_scheduled_runs:
                        break
                    existing = self._tasks.get(str(record.run_id))
                    if existing is not None and not existing.done():
                        continue
                    if await self._repository.is_cancellation_requested(str(record.run_id)):
                        made_progress = await self._complete_cancellation(record) or made_progress
                        continue
                    if record.status is RunStatus.RUNNING:
                        record = self._transition(record, RunStatus.PENDING, recovery=True)
                        try:
                            await self._repository.save(record)
                        except ConcurrentRunUpdateError:
                            made_progress = True
                            continue
                        made_progress = True
                    if self._schedule(record):
                        scheduled += 1
                        made_progress = True
                if not made_progress:
                    break
            if scheduled:
                logger.info("Recovered %d optimization runs", scheduled)

    async def _execute(self, run_id: str) -> None:
        try:
            async with self._semaphore:
                record = await self.get(run_id)
                if await self._repository.is_cancellation_requested(run_id):
                    await self._complete_cancellation(record)
                    return
                running = self._transition(record, RunStatus.RUNNING)
                await self._repository.save(running)
                logger.info("Optimization run %s started", run_id)

                result = await self._workflow.execute(running.request, run_id)
                if await self._repository.is_cancellation_requested(run_id):
                    await self._complete_cancellation(running)
                    return
                await self._complete(running, result)
        except asyncio.CancelledError:
            if not self._stopping:
                logger.info("Optimization run %s execution cancelled", run_id)
            raise
        except ConcurrentRunUpdateError:
            logger.info("Optimization run %s observed a concurrent lifecycle update", run_id)
            await self._converge_lifecycle_conflict(run_id)
        except Exception:
            logger.exception("Optimization run %s failed", run_id)
            current = await self._repository.get(run_id)
            if current is not None and current.status not in self._TERMINAL:
                failed = self._transition(
                    current,
                    RunStatus.FAILED,
                    error="Workflow execution failed",
                )
                try:
                    await self._repository.save(failed)
                except ConcurrentRunUpdateError:
                    await self._converge_lifecycle_conflict(run_id)

    async def _converge_lifecycle_conflict(self, run_id: str) -> None:
        current = await self._repository.get(run_id)
        if current is None or current.status in self._TERMINAL:
            return
        if await self._repository.is_cancellation_requested(run_id):
            await self._complete_cancellation(current)

    async def _complete_cancellation(self, record: RunRecord) -> bool:
        """Converge a durable cancellation intent after a crash or race."""

        run_id = str(record.run_id)
        for _ in range(self._CAS_RETRY_LIMIT):
            current = await self.get(run_id)
            if current.status is RunStatus.CANCELED or current.status in self._TERMINAL:
                return True
            if not await self._repository.is_cancellation_requested(run_id):
                return False
            cancelled = self._transition(
                current,
                RunStatus.CANCELED,
                canceled_at=datetime.now(UTC),
            )
            try:
                await self._repository.save(cancelled)
            except ConcurrentRunUpdateError:
                continue
            logger.info("Optimization run %s cancellation completed", run_id)
            return True
        logger.warning("Optimization run %s cancellation convergence exhausted retries", run_id)
        return False

    async def _complete(self, record: RunRecord, result: OptimizationResult) -> None:
        failed = result.status is OptimizationStatus.FAILED
        status = RunStatus.FAILED if failed else RunStatus.AWAITING_APPROVAL
        completed = self._transition(record, status, result=result)
        await self._repository.save(completed)
        logger.info("Optimization run %s completed with status %s", record.run_id, status.value)

    @staticmethod
    def _transition(
        record: RunRecord,
        target: RunStatus,
        *,
        recovery: bool = False,
        **updates: object,
    ) -> RunRecord:
        allowed = can_transition_run(record.status, target)
        if recovery and record.status is RunStatus.RUNNING and target is RunStatus.PENDING:
            allowed = True
        if not allowed:
            raise RunStateConflictError(
                str(record.run_id), record.status, f"transition to {target}"
            )
        return record.model_copy(
            update={
                "revision": record.revision + 1,
                "status": target,
                "updated_at": datetime.now(UTC),
                **updates,
            }
        )


def fingerprint_request(request: BaseModel) -> str:
    """Hash semantic request content for tenant-scoped idempotency."""

    payload = request.model_dump(mode="json", exclude={"request_id", "requested_at"})
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "ConcurrentRunUpdateError",
    "IdempotencyConflictError",
    "RunNotFoundError",
    "RunQueueFullError",
    "RunService",
    "RunStateConflictError",
    "ServiceShuttingDownError",
    "fingerprint_request",
]
