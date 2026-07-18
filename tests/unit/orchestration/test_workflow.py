"""LangGraph orchestration tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentStatus,
    DemandAnalysisOutput,
    OptimizationRequest,
    OptimizationStatus,
    PricingAction,
)
from revenue_manager.orchestration import RevenueOptimizationWorkflow


@pytest.mark.asyncio
async def test_full_workflow_returns_safe_structured_recommendation(
    optimization_request: OptimizationRequest,
) -> None:
    result = await RevenueOptimizationWorkflow().execute(optimization_request, uuid4())

    assert result.status is OptimizationStatus.SUCCESS
    assert result.pricing_recommendation.status is AgentStatus.SUCCESS
    assert result.pricing_recommendation.guardrails_passed
    assert result.pricing_recommendation.action in set(PricingAction)
    assert result.executive_summary.guardrails_passed
    assert result.advisory_only
    assert result.human_approval_required
    assert result.executive_summary.evidence


@pytest.mark.asyncio
async def test_workflow_fails_closed_without_reliable_demand(
    optimization_request: OptimizationRequest,
) -> None:
    request = optimization_request.model_copy(update={"demand_history": []})

    result = await RevenueOptimizationWorkflow().execute(request, uuid4())

    assert result.status is OptimizationStatus.FAILED
    assert result.pricing_recommendation.action is PricingAction.HOLD
    assert result.pricing_recommendation.recommended_price == request.product.current_price
    assert not result.pricing_recommendation.guardrails_passed


class ExplodingDemandAgent:
    @property
    def name(self) -> str:
        return "demand_analysis"

    async def run(
        self, payload: OptimizationRequest, context: AgentExecutionContext
    ) -> DemandAnalysisOutput:
        del payload, context
        raise RuntimeError("boom")


@pytest.mark.asyncio
async def test_workflow_contains_agent_exception(
    optimization_request: OptimizationRequest,
) -> None:
    workflow = RevenueOptimizationWorkflow(demand_agent=ExplodingDemandAgent())

    result = await workflow.execute(optimization_request, uuid4())

    assert result.demand_analysis.status is AgentStatus.FAILED
    assert result.pricing_recommendation.action is PricingAction.HOLD
    assert not result.pricing_recommendation.guardrails_passed
