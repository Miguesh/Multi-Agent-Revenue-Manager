"""SQLAlchemy implementation of durable run persistence."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from enum import Enum
from typing import Any, cast

from sqlalchemy import Select, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from revenue_manager.adapters.persistence.models import RunRow
from revenue_manager.application.models import RunRecord, RunStatus
from revenue_manager.application.ports import RunRepository
from revenue_manager.application.run_service import (
    ConcurrentRunUpdateError,
    IdempotencyConflictError,
    fingerprint_request,
)


class RunAlreadyExistsError(RuntimeError):
    """A run with the same identifier already exists."""


class SQLAlchemyRunRepository(RunRepository):
    """Persist application run records without leaking ORM models inward."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create(self, record: RunRecord) -> None:
        async with self._session_factory() as session, session.begin():
            session.add(_row_from_record(record))
            try:
                await session.flush()
            except IntegrityError as error:
                raise RunAlreadyExistsError(str(record.run_id)) from error

    async def create_idempotent(
        self,
        record: RunRecord,
        *,
        idempotency_key: str | None,
        request_hash: str,
    ) -> tuple[RunRecord, bool]:
        """Atomically create a run, returning the prior run for a repeated key."""

        tenant_id = record.request.tenant_id
        if idempotency_key:
            existing = await self.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is not None:
                prior, prior_hash = existing
                if prior_hash != request_hash:
                    raise IdempotencyConflictError(idempotency_key)
                return prior, False

        row = _row_from_record(
            record,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        try:
            async with self._session_factory() as session, session.begin():
                session.add(row)
                await session.flush()
        except IntegrityError as error:
            if not idempotency_key:
                raise RunAlreadyExistsError(str(record.run_id)) from error
            existing = await self.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is None:
                raise
            prior, prior_hash = existing
            if prior_hash != request_hash:
                raise IdempotencyConflictError(idempotency_key) from error
            return prior, False
        return record, True

    async def get(self, run_id: str) -> RunRecord | None:
        async with self._session_factory() as session:
            row = await session.get(RunRow, str(run_id))
            return _record_from_row(row) if row is not None else None

    async def save(self, record: RunRecord) -> None:
        async with self._session_factory() as session, session.begin():
            if record.revision <= 1:
                row = await session.get(RunRow, str(record.run_id))
                if row is not None:
                    raise ConcurrentRunUpdateError(str(record.run_id))
                session.add(_row_from_record(record))
                return

            values = _update_values(record)
            values["version"] = record.revision
            conditions = [
                RunRow.run_id == str(record.run_id),
                RunRow.version == record.revision - 1,
            ]
            if record.status is not RunStatus.CANCELED:
                conditions.append(RunRow.cancellation_requested.is_(False))
            statement = update(RunRow).where(*conditions).values(**values)
            result = cast(CursorResult[Any], await session.execute(statement))
            if result.rowcount != 1:
                raise ConcurrentRunUpdateError(str(record.run_id))

    async def get_by_idempotency_key(
        self, tenant_id: str, key: str
    ) -> tuple[RunRecord, str] | None:
        statement = select(RunRow).where(
            RunRow.tenant_id == tenant_id,
            RunRow.idempotency_key == key,
        )
        async with self._session_factory() as session:
            row = await session.scalar(statement)
            if row is None:
                return None
            return _record_from_row(row), row.request_hash

    async def list_recoverable(self, *, limit: int = 100) -> list[RunRecord]:
        recoverable = {_enum_value(RunStatus.PENDING), _enum_value(RunStatus.RUNNING)}
        return await self.list_by_status(recoverable, limit=limit)

    async def list_by_status(
        self, statuses: Iterable[str], *, limit: int | None = None
    ) -> list[RunRecord]:
        normalized = list(statuses)
        if not normalized:
            return []
        statement: Select[tuple[RunRow]] = (
            select(RunRow).where(RunRow.status.in_(normalized)).order_by(RunRow.created_at.asc())
        )
        if limit is not None:
            statement = statement.limit(max(0, limit))
        async with self._session_factory() as session:
            rows = (await session.scalars(statement)).all()
            return [_record_from_row(row) for row in rows]

    async def request_cancellation(self, run_id: str, *, expected_revision: int) -> bool:
        async with self._session_factory() as session, session.begin():
            cancellable = {
                _enum_value(RunStatus.PENDING),
                _enum_value(RunStatus.RUNNING),
                _enum_value(RunStatus.AWAITING_APPROVAL),
            }
            statement = (
                update(RunRow)
                .where(
                    RunRow.run_id == str(run_id),
                    RunRow.version == expected_revision,
                    RunRow.status.in_(cancellable),
                    RunRow.cancellation_requested.is_(False),
                )
                .values(
                    cancellation_requested=True,
                    updated_at=datetime.now(UTC),
                    version=expected_revision + 1,
                )
            )
            result = cast(CursorResult[Any], await session.execute(statement))
            return result.rowcount == 1

    async def is_cancellation_requested(self, run_id: str) -> bool:
        async with self._session_factory() as session:
            row = await session.get(RunRow, str(run_id))
            return bool(row and row.cancellation_requested)


def _row_from_record(
    record: RunRecord,
    *,
    idempotency_key: str | None = None,
    request_hash: str | None = None,
) -> RunRow:
    payload = record.model_dump(mode="json")
    request = record.request.model_dump(mode="json")
    result = record.result.model_dump(mode="json") if record.result is not None else None
    return RunRow(
        run_id=str(record.run_id),
        request_id=str(request.get("request_id", record.run_id)),
        tenant_id=str(request["tenant_id"]),
        status=_enum_value(record.status),
        idempotency_key=idempotency_key or record.idempotency_key,
        request_hash=request_hash or fingerprint_request(record.request),
        request_payload=request,
        result_payload=result,
        error_payload={"detail": record.error} if record.error else None,
        failure_detail=record.error,
        cancellation_requested=False,
        approved_at=record.approved_at,
        approved_by=record.approved_by,
        approval_note=record.approval_note,
        canceled_at=record.canceled_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        started_at=_result_datetime(payload, result, "started_at"),
        completed_at=_result_datetime(payload, result, "completed_at"),
        version=record.revision,
    )


def _update_values(record: RunRecord) -> dict[str, object]:
    payload = record.model_dump(mode="json")
    result = record.result.model_dump(mode="json") if record.result is not None else None
    values: dict[str, object] = {
        "status": _enum_value(record.status),
        "request_payload": record.request.model_dump(mode="json"),
        "result_payload": result,
        "error_payload": {"detail": record.error} if record.error else None,
        "failure_detail": record.error,
        "approved_at": record.approved_at,
        "approved_by": record.approved_by,
        "approval_note": record.approval_note,
        "canceled_at": record.canceled_at,
        "updated_at": record.updated_at,
        "started_at": _result_datetime(payload, result, "started_at"),
        "completed_at": _result_datetime(payload, result, "completed_at"),
    }
    if record.idempotency_key is not None:
        values["idempotency_key"] = record.idempotency_key
    return values


def _record_from_row(row: RunRow) -> RunRecord:
    return RunRecord.model_validate(
        {
            "schema_version": "1.0",
            "run_id": row.run_id,
            "revision": row.version,
            "request": row.request_payload,
            "status": row.status,
            "result": row.result_payload,
            "error": row.failure_detail,
            "idempotency_key": row.idempotency_key,
            "created_at": _ensure_aware(row.created_at),
            "updated_at": _ensure_aware(row.updated_at),
            "approved_at": _ensure_aware(row.approved_at),
            "approved_by": row.approved_by,
            "approval_note": row.approval_note,
            "canceled_at": _ensure_aware(row.canceled_at),
        }
    )


def _ensure_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _enum_value(value: object) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _result_datetime(
    record_payload: dict[str, Any],
    result_payload: dict[str, object] | None,
    key: str,
) -> datetime | None:
    raw = result_payload.get(key) if result_payload else record_payload.get(key)
    if raw is None or isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return None
