"""Framework-independent ports implemented by infrastructure adapters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol, TypeVar

from pydantic import BaseModel

from revenue_manager.application.models import (
    AgentExecutionContext,
    JsonValue,
    MemoryRecord,
    OptimizationRequest,
    OptimizationResult,
    RunRecord,
)

InputT = TypeVar("InputT", bound=BaseModel, contravariant=True)
OutputT = TypeVar("OutputT", bound=BaseModel, covariant=True)
ToolInputT = TypeVar("ToolInputT", bound=BaseModel)
ToolOutputT = TypeVar("ToolOutputT", bound=BaseModel, covariant=True)
ResponseT = TypeVar("ResponseT", bound=BaseModel)


class AgentPort(Protocol[InputT, OutputT]):
    """One independently deployable agent capability."""

    @property
    def name(self) -> str: ...

    async def run(self, payload: InputT, context: AgentExecutionContext) -> OutputT: ...


class StructuredModelPort(Protocol):
    """Provider-neutral structured generation interface."""

    @property
    def is_configured(self) -> bool: ...

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[ResponseT],
        context: Mapping[str, JsonValue] | None = None,
    ) -> ResponseT: ...


class ToolPort(Protocol[ToolInputT, ToolOutputT]):
    """Schema-declared, least-privilege agent tool."""

    @property
    def name(self) -> str: ...

    @property
    def input_model(self) -> type[ToolInputT]: ...

    @property
    def output_model(self) -> type[ToolOutputT]: ...

    async def invoke(self, payload: ToolInputT, context: AgentExecutionContext) -> ToolOutputT: ...


type AnyToolPort = ToolPort[BaseModel, BaseModel]


class AgentToolExecutorPort(Protocol):
    """Least-privilege tool view bound to exactly one agent."""

    @property
    def available_tools(self) -> frozenset[str]: ...

    async def invoke(
        self,
        *,
        name: str,
        payload: ToolInputT,
        output_model: type[ToolOutputT],
        context: AgentExecutionContext,
    ) -> ToolOutputT: ...


class MemoryPort(Protocol):
    """Tenant-scoped episodic memory."""

    async def remember(self, record: MemoryRecord) -> None: ...

    async def recall(
        self, *, namespace: str, query: str, limit: int = 10
    ) -> Sequence[MemoryRecord]: ...


class RunRepository(Protocol):
    """Durable optimization-run storage."""

    async def create(self, record: RunRecord) -> None: ...

    async def create_idempotent(
        self,
        record: RunRecord,
        *,
        idempotency_key: str | None,
        request_hash: str,
    ) -> tuple[RunRecord, bool]: ...

    async def get(self, run_id: str) -> RunRecord | None: ...

    async def get_by_idempotency_key(
        self, tenant_id: str, key: str
    ) -> tuple[RunRecord, str] | None: ...

    async def save(self, record: RunRecord) -> None: ...

    async def list_recoverable(self, *, limit: int = 100) -> list[RunRecord]: ...

    async def request_cancellation(self, run_id: str, *, expected_revision: int) -> bool: ...

    async def is_cancellation_requested(self, run_id: str) -> bool: ...


class WorkflowPort(Protocol):
    """Executable optimization workflow boundary."""

    async def execute(self, request: OptimizationRequest, run_id: str) -> OptimizationResult: ...


class RunServicePort(Protocol):
    """Use cases exposed to delivery adapters."""

    @property
    def active_count(self) -> int: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def submit(
        self,
        request: OptimizationRequest,
        *,
        idempotency_key: str | None,
    ) -> tuple[RunRecord, bool]: ...

    async def get(self, run_id: str) -> RunRecord: ...

    async def cancel(self, run_id: str) -> RunRecord: ...

    async def approve(
        self,
        run_id: str,
        *,
        approved_by: str | None = None,
        note: str | None = None,
    ) -> RunRecord: ...


class ResultPublisherPort(Protocol):
    """Optional boundary for downstream recommendation delivery."""

    async def publish(self, result: OptimizationResult) -> None: ...


__all__ = [
    "AgentPort",
    "AgentToolExecutorPort",
    "AnyToolPort",
    "MemoryPort",
    "ResultPublisherPort",
    "RunRepository",
    "RunServicePort",
    "StructuredModelPort",
    "ToolPort",
    "WorkflowPort",
]
