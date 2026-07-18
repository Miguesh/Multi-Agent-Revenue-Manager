"""Specialized deterministic-agent tests."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import pytest

from revenue_manager.agents import (
    CompetitorAnalysisAgent,
    DemandAnalysisAgent,
    MarketResearchAgent,
    ReviewAnalysisAgent,
)
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentStatus,
    CompetitivePosition,
    MarketTrend,
    MemoryRecord,
    OptimizationRequest,
)


def context_for(request: OptimizationRequest) -> AgentExecutionContext:
    return AgentExecutionContext(run_id=uuid4(), request_id=request.request_id)


@pytest.mark.asyncio
async def test_evidence_agents_return_typed_sourced_outputs(
    optimization_request: OptimizationRequest,
) -> None:
    context = context_for(optimization_request)

    market = await MarketResearchAgent().run(optimization_request, context)
    competitor = await CompetitorAnalysisAgent().run(optimization_request, context)
    demand = await DemandAnalysisAgent().run(optimization_request, context)
    reviews = await ReviewAnalysisAgent().run(optimization_request, context)

    assert market.status is AgentStatus.SUCCESS
    assert market.trend is MarketTrend.GROWING
    assert len(market.evidence) == len(optimization_request.market_signals)
    assert competitor.position in {
        CompetitivePosition.AT_MARKET,
        CompetitivePosition.BELOW_MARKET,
        CompetitivePosition.ABOVE_MARKET,
    }
    assert competitor.active_promotions == 1
    assert demand.reliable
    assert demand.elasticity is not None
    assert demand.elasticity < 0
    assert reviews.review_count == 3
    assert "quality" in reviews.positive_themes


class RecordingMemory:
    def __init__(self, *, fail: bool = False) -> None:
        self.records: list[MemoryRecord] = []
        self.fail = fail

    async def remember(self, record: MemoryRecord) -> None:
        if self.fail:
            raise RuntimeError("memory unavailable")
        self.records.append(record)

    async def recall(
        self, *, namespace: str, query: str, limit: int = 10
    ) -> Sequence[MemoryRecord]:
        del query
        return [record for record in self.records if record.namespace == namespace][:limit]


@pytest.mark.asyncio
async def test_agent_memory_is_tenant_and_product_scoped(
    optimization_request: OptimizationRequest,
) -> None:
    memory = RecordingMemory()

    await MarketResearchAgent(memory=memory).run(
        optimization_request, context_for(optimization_request)
    )

    assert len(memory.records) == 1
    assert memory.records[0].namespace.startswith(
        "tenant/tenant-demo/product/sku-coffee-1kg/agent/"
    )


@pytest.mark.asyncio
async def test_memory_failure_degrades_without_losing_agent_output(
    optimization_request: OptimizationRequest,
) -> None:
    output = await MarketResearchAgent(memory=RecordingMemory(fail=True)).run(
        optimization_request, context_for(optimization_request)
    )

    assert output.status is AgentStatus.SUCCESS
    assert any("memory write failed" in warning.lower() for warning in output.warnings)
