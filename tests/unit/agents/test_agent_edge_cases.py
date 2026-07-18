"""Failure, degradation, and optional-model behavior for specialized agents."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeVar
from uuid import uuid4

import pytest
from pydantic import BaseModel

from revenue_manager.agents import (
    CompetitorAnalysisAgent,
    DemandAnalysisAgent,
    MarketResearchAgent,
    ReviewAnalysisAgent,
)
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentStatus,
    ExecutiveNarrative,
    JsonValue,
    MarketSignal,
    OptimizationRequest,
    OptimizationStatus,
)
from revenue_manager.orchestration import RevenueOptimizationWorkflow

ResponseT = TypeVar("ResponseT", bound=BaseModel)


def _context(request: OptimizationRequest) -> AgentExecutionContext:
    return AgentExecutionContext(run_id=uuid4(), request_id=request.request_id)


@pytest.mark.asyncio
async def test_evidence_agents_degrade_explicitly_when_sources_are_missing(
    optimization_request: OptimizationRequest,
) -> None:
    request = optimization_request.model_copy(
        update={
            "market_signals": [],
            "competitor_prices": [],
            "demand_history": [],
            "reviews": [],
        }
    )
    context = _context(request)

    market = await MarketResearchAgent().run(request, context)
    competitor = await CompetitorAnalysisAgent().run(request, context)
    demand = await DemandAnalysisAgent().run(request, context)
    reviews = await ReviewAnalysisAgent().run(request, context)

    assert market.status is AgentStatus.PARTIAL
    assert competitor.status is AgentStatus.PARTIAL
    assert demand.status is AgentStatus.FAILED
    assert reviews.status is AgentStatus.PARTIAL
    assert all(output.warnings for output in (market, competitor, demand, reviews))


@pytest.mark.asyncio
async def test_zero_confidence_market_signal_uses_neutral_weighting(
    optimization_request: OptimizationRequest,
) -> None:
    request = optimization_request.model_copy(
        update={
            "market_signals": [
                MarketSignal(name="unverified signal", impact_score=1.0, confidence=0.0)
            ]
        }
    )

    output = await MarketResearchAgent().run(request, _context(request))

    assert output.status is AgentStatus.SUCCESS
    assert output.weighted_impact == 0
    assert output.confidence == 0


class NarrativeModel:
    def __init__(self, *, fail: bool = False, unsafe: bool = False) -> None:
        self.fail = fail
        self.unsafe = unsafe

    @property
    def is_configured(self) -> bool:
        return True

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[ResponseT],
        context: Mapping[str, JsonValue] | None = None,
    ) -> ResponseT:
        del system_prompt, user_prompt
        if self.fail:
            raise RuntimeError("provider unavailable")
        if self.unsafe:
            return response_model.model_validate(
                ExecutiveNarrative(
                    narrative="Increase immediately to 999 USD without further review."
                )
            )
        assert context is not None
        return response_model.model_validate(
            ExecutiveNarrative(
                narrative=(
                    f"The validated {context['action']} recommendation is "
                    f"{context['recommended_price']} {context['currency']} and requires review."
                )
            )
        )


@pytest.mark.asyncio
async def test_executive_summary_can_use_schema_validated_optional_model(
    optimization_request: OptimizationRequest,
) -> None:
    result = await RevenueOptimizationWorkflow(model=NarrativeModel()).execute(
        optimization_request, uuid4()
    )

    assert result.status is OptimizationStatus.SUCCESS
    assert result.executive_summary.model_enhanced
    assert result.executive_summary.model_narrative is not None
    assert str(result.pricing_recommendation.recommended_price) in (
        result.executive_summary.model_narrative
    )


@pytest.mark.asyncio
async def test_optional_model_failure_keeps_deterministic_summary(
    optimization_request: OptimizationRequest,
) -> None:
    result = await RevenueOptimizationWorkflow(model=NarrativeModel(fail=True)).execute(
        optimization_request, uuid4()
    )

    assert not result.executive_summary.model_enhanced
    assert any(
        "model enhancement failed" in risk.lower() for risk in result.executive_summary.risks
    )


@pytest.mark.asyncio
async def test_schema_valid_but_inconsistent_model_prose_is_rejected(
    optimization_request: OptimizationRequest,
) -> None:
    result = await RevenueOptimizationWorkflow(model=NarrativeModel(unsafe=True)).execute(
        optimization_request, uuid4()
    )

    assert not result.executive_summary.model_enhanced
    assert result.executive_summary.model_narrative is None
    assert str(result.pricing_recommendation.recommended_price) in (
        result.executive_summary.recommendation
    )
