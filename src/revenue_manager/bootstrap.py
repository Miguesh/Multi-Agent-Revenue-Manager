"""Composition root for infrastructure and application services."""

from __future__ import annotations

from dataclasses import dataclass

from revenue_manager.adapters.llm import OpenAIStructuredModel
from revenue_manager.adapters.persistence import (
    Database,
    SQLAlchemyMemoryStore,
    SQLAlchemyRunRepository,
)
from revenue_manager.adapters.tools import build_default_tool_registry
from revenue_manager.application.run_service import RunService
from revenue_manager.config import Settings, get_settings
from revenue_manager.interfaces.api.metrics import Metrics
from revenue_manager.logging import get_logger
from revenue_manager.orchestration.workflow import RevenueOptimizationWorkflow

logger = get_logger(__name__)


@dataclass(slots=True)
class Container:
    """Explicitly wired dependencies and their process lifecycle."""

    settings: Settings
    database: Database
    repository: SQLAlchemyRunRepository
    memory: SQLAlchemyMemoryStore
    model: OpenAIStructuredModel
    workflow: RevenueOptimizationWorkflow
    run_service: RunService
    metrics: Metrics
    _started: bool = False

    async def start(self) -> None:
        if self._started:
            return
        await self.database.start(create_schema=self.settings.auto_create_schema)
        await self.run_service.start()
        self._started = True
        logger.info(
            "application.started",
            environment=self.settings.environment,
            model_configured=self.model.is_configured,
        )

    async def close(self) -> None:
        if not self._started:
            return
        await self.run_service.stop()
        await self.model.close()
        await self.database.dispose()
        self._started = False
        logger.info("application.stopped")


def build_container(
    settings: Settings | None = None,
    *,
    workflow: RevenueOptimizationWorkflow | None = None,
) -> Container:
    """Build the production dependency graph without starting external resources."""

    resolved = settings or get_settings()
    database = Database(
        resolved.database_url,
        echo=resolved.database_echo,
        pool_size=resolved.database_pool_size,
        max_overflow=resolved.database_max_overflow,
    )
    repository = SQLAlchemyRunRepository(database.session_factory)
    memory = SQLAlchemyMemoryStore(database.session_factory)
    model = OpenAIStructuredModel(
        api_key=resolved.openai_api_key_value,
        model=resolved.openai_model,
        reasoning_effort=resolved.openai_reasoning_effort,
        verbosity=resolved.openai_verbosity,
        timeout_seconds=resolved.openai_timeout_seconds,
        max_retries=resolved.openai_max_retries,
        max_output_tokens=resolved.openai_max_output_tokens,
        store=resolved.openai_store,
    )
    active_model = model if resolved.agent_execution_mode == "openai" else None
    active_workflow = workflow or RevenueOptimizationWorkflow(
        model=active_model,
        memory=memory,
        tool_registry=build_default_tool_registry(),
    )
    run_service = RunService(
        repository=repository,
        workflow=active_workflow,
        max_concurrent_runs=resolved.max_concurrent_runs,
        max_queued_runs=resolved.max_queued_runs,
        shutdown_grace_seconds=resolved.shutdown_grace_seconds,
    )
    return Container(
        settings=resolved,
        database=database,
        repository=repository,
        memory=memory,
        model=model,
        workflow=active_workflow,
        run_service=run_service,
        metrics=Metrics(),
    )
