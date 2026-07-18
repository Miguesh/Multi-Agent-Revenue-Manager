"""SQL-backed implementation of tenant-scoped episodic agent memory."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from revenue_manager.adapters.persistence.models import MemoryRow
from revenue_manager.application.models import MemoryRecord
from revenue_manager.application.ports import MemoryPort


class SQLAlchemyMemoryStore(MemoryPort):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def remember(self, record: MemoryRecord) -> None:
        statement = select(MemoryRow).where(
            MemoryRow.namespace == record.namespace,
            MemoryRow.key == record.key,
        )
        async with self._session_factory() as session, session.begin():
            row = await session.scalar(statement.with_for_update())
            if row is None:
                session.add(
                    MemoryRow(
                        namespace=record.namespace,
                        key=record.key,
                        content=record.content,
                        metadata_payload=record.metadata,
                        created_at=record.created_at,
                    )
                )
            else:
                row.content = record.content
                row.metadata_payload = record.metadata
                row.created_at = record.created_at

    async def recall(
        self,
        *,
        namespace: str,
        query: str,
        limit: int = 10,
    ) -> Sequence[MemoryRecord]:
        statement = select(MemoryRow).where(MemoryRow.namespace == namespace)
        if query.strip():
            statement = statement.where(MemoryRow.content.contains(query, autoescape=True))
        statement = statement.order_by(MemoryRow.created_at.desc()).limit(max(0, limit))
        async with self._session_factory() as session:
            rows = (await session.scalars(statement)).all()
        return [
            MemoryRecord(
                namespace=row.namespace,
                key=row.key,
                content=row.content,
                metadata=row.metadata_payload,
                created_at=(
                    row.created_at.replace(tzinfo=UTC)
                    if row.created_at.tzinfo is None
                    else row.created_at
                ),
            )
            for row in rows
        ]
