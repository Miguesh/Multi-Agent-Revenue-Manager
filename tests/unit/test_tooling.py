"""Least-privilege tool policy, integration, and catalog contract tests."""

from __future__ import annotations

import asyncio
from typing import cast
from uuid import uuid4

import pytest
from pydantic import BaseModel

from revenue_manager.adapters.tools.deterministic import (
    CompetitorPriceAggregator,
    DemandElasticityCalculator,
    ExecutiveResultValidator,
    MarketSignalAggregator,
    PricingGuardrailValidator,
    ReviewSignalAnalyzer,
    build_default_tool_registry,
)
from revenue_manager.agents import MarketResearchAgent
from revenue_manager.application.agent_catalog import (
    AGENT_DECLARATIONS,
    DECLARED_TOOL_NAMES,
)
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentStatus,
    OptimizationRequest,
    OptimizationStatus,
)
from revenue_manager.application.ports import AnyToolPort
from revenue_manager.application.tool_models import (
    CompetitorPriceAggregationInput,
    CompetitorPriceAggregationOutput,
    ExecutiveResultValidationOutput,
    MarketSignalAggregationInput,
    MarketSignalAggregationOutput,
)
from revenue_manager.application.tooling import (
    ToolAccessDeniedError,
    ToolContractError,
    ToolNotFoundError,
    ToolRegistry,
    ToolTimeoutError,
)
from revenue_manager.interfaces.api.auth import Principal
from revenue_manager.interfaces.api.routes import list_agents
from revenue_manager.orchestration import RevenueOptimizationWorkflow


def _context(request: OptimizationRequest) -> AgentExecutionContext:
    return AgentExecutionContext(run_id=uuid4(), request_id=request.request_id)


class _SlowMarketTool:
    name = "market_signal_aggregator"
    input_model = MarketSignalAggregationInput
    output_model = MarketSignalAggregationOutput

    async def invoke(
        self, payload: MarketSignalAggregationInput, context: AgentExecutionContext
    ) -> MarketSignalAggregationOutput:
        del payload, context
        await asyncio.sleep(0.05)
        return MarketSignalAggregationOutput(
            weighted_impact=0,
            trend="stable",
            demand_multiplier=1,
            confidence=0,
            signal_count=1,
        )


class _MalformedMarketTool:
    name = "market_signal_aggregator"
    input_model = MarketSignalAggregationInput
    output_model = MarketSignalAggregationOutput

    async def invoke(
        self, payload: MarketSignalAggregationInput, context: AgentExecutionContext
    ) -> MarketSignalAggregationOutput:
        del payload, context
        wrong_output = ExecutiveResultValidationOutput(
            valid=False,
            headline="invalid",
            recommendation="invalid",
        )
        return cast(MarketSignalAggregationOutput, wrong_output)


class _RecordingTool:
    def __init__(self, delegate: AnyToolPort, calls: set[str]) -> None:
        self._delegate = delegate
        self._calls = calls

    @property
    def name(self) -> str:
        return self._delegate.name

    @property
    def input_model(self) -> type[BaseModel]:
        return self._delegate.input_model

    @property
    def output_model(self) -> type[BaseModel]:
        return self._delegate.output_model

    async def invoke(self, payload: BaseModel, context: AgentExecutionContext) -> BaseModel:
        self._calls.add(self.name)
        return await self._delegate.invoke(payload, context)


@pytest.mark.asyncio
async def test_executor_denies_known_tool_not_declared_for_agent(
    optimization_request: OptimizationRequest,
) -> None:
    registry = build_default_tool_registry()
    executor = registry.for_agent(
        agent_name=MarketResearchAgent.name,
        allowed_tools=MarketResearchAgent.supported_tools,
    )

    with pytest.raises(ToolAccessDeniedError):
        await executor.invoke(
            name="competitor_price_aggregator",
            payload=CompetitorPriceAggregationInput(
                current_price=optimization_request.product.current_price,
                observations=optimization_request.competitor_prices,
            ),
            output_model=CompetitorPriceAggregationOutput,
            context=_context(optimization_request),
        )

    assert executor.available_tools == MarketResearchAgent.supported_tools


@pytest.mark.asyncio
async def test_executor_rejects_unknown_tool(optimization_request: OptimizationRequest) -> None:
    executor = build_default_tool_registry().for_agent(
        agent_name=MarketResearchAgent.name,
        allowed_tools=MarketResearchAgent.supported_tools,
    )

    with pytest.raises(ToolNotFoundError):
        await executor.invoke(
            name="commerce_price_writer",
            payload=MarketSignalAggregationInput(signals=optimization_request.market_signals),
            output_model=MarketSignalAggregationOutput,
            context=_context(optimization_request),
        )


@pytest.mark.asyncio
async def test_executor_enforces_timeout_and_agent_degrades_safely(
    optimization_request: OptimizationRequest,
) -> None:
    registry = ToolRegistry([cast(AnyToolPort, _SlowMarketTool())], timeout_seconds=0.001)
    executor = registry.for_agent(
        agent_name=MarketResearchAgent.name,
        allowed_tools=MarketResearchAgent.supported_tools,
    )
    payload = MarketSignalAggregationInput(signals=optimization_request.market_signals)

    with pytest.raises(ToolTimeoutError):
        await executor.invoke(
            name="market_signal_aggregator",
            payload=payload,
            output_model=MarketSignalAggregationOutput,
            context=_context(optimization_request),
        )

    output = await MarketResearchAgent(tool_executor=executor).run(
        optimization_request, _context(optimization_request)
    )
    assert output.status is AgentStatus.PARTIAL
    assert output.confidence == 0
    assert output.warnings == ["The market aggregation tool failed or exceeded its budget."]


@pytest.mark.asyncio
async def test_executor_rejects_malformed_output_type(
    optimization_request: OptimizationRequest,
) -> None:
    registry = ToolRegistry([cast(AnyToolPort, _MalformedMarketTool())])
    executor = registry.for_agent(
        agent_name=MarketResearchAgent.name,
        allowed_tools=MarketResearchAgent.supported_tools,
    )

    with pytest.raises(ToolContractError, match="invalid output type"):
        await executor.invoke(
            name="market_signal_aggregator",
            payload=MarketSignalAggregationInput(signals=optimization_request.market_signals),
            output_model=MarketSignalAggregationOutput,
            context=_context(optimization_request),
        )


@pytest.mark.asyncio
async def test_real_workflow_invokes_each_declared_read_only_tool(
    optimization_request: OptimizationRequest,
) -> None:
    calls: set[str] = set()
    delegates = [
        cast(AnyToolPort, MarketSignalAggregator()),
        cast(AnyToolPort, CompetitorPriceAggregator()),
        cast(AnyToolPort, DemandElasticityCalculator()),
        cast(AnyToolPort, ReviewSignalAnalyzer()),
        cast(AnyToolPort, PricingGuardrailValidator()),
        cast(AnyToolPort, ExecutiveResultValidator()),
    ]
    registry = ToolRegistry([cast(AnyToolPort, _RecordingTool(tool, calls)) for tool in delegates])

    result = await RevenueOptimizationWorkflow(tool_registry=registry).execute(
        optimization_request, uuid4()
    )

    assert result.status is OptimizationStatus.SUCCESS
    assert result.pricing_recommendation.guardrails_passed
    assert result.executive_summary.guardrails_passed
    assert calls == DECLARED_TOOL_NAMES


@pytest.mark.asyncio
async def test_agent_api_catalog_comes_from_runtime_declarations_and_registry() -> None:
    catalog = await list_agents(Principal(tenant_id=None, authenticated=False, subject="test"))
    registry = build_default_tool_registry()
    expected = {
        declaration.name.value: (
            sorted(declaration.supported_tools),
            declaration.output_model.__name__,
        )
        for declaration in AGENT_DECLARATIONS
    }

    assert registry.names == DECLARED_TOOL_NAMES
    assert {
        descriptor.name: (descriptor.tools, descriptor.output_schema)
        for descriptor in catalog.agents
    } == expected
    assert all(descriptor.tools for descriptor in catalog.agents)
    assert "commerce_price_writer" not in registry.names
