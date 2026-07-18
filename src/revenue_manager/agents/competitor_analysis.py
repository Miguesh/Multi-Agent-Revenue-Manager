"""Deterministic competitor-price comparison agent."""

from __future__ import annotations

from decimal import Decimal
from statistics import median

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    CompetitivePosition,
    CompetitorAnalysisOutput,
    OptimizationRequest,
)
from revenue_manager.application.tool_models import (
    CompetitorPriceAggregationInput,
    CompetitorPriceAggregationOutput,
)
from revenue_manager.application.tooling import ToolInvocationError


class CompetitorAnalysisAgent(BaseAgent[OptimizationRequest, CompetitorAnalysisOutput]):
    """Compare the current price with sourced competitor observations."""

    declaration = declaration_for(AgentName.COMPETITOR_ANALYSIS)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, request: OptimizationRequest, context: AgentExecutionContext
    ) -> CompetitorAnalysisOutput:
        observations = request.competitor_prices
        if not observations:
            output = CompetitorAnalysisOutput(
                status=AgentStatus.PARTIAL,
                confidence=0.0,
                summary="No competitor prices were supplied.",
                warnings=["Competitive positioning could not be evaluated."],
            )
            return await self._finalize(output, request, context)

        prices = [item.price for item in observations]
        if self.tool_executor is not None:
            try:
                analysis = await self._invoke_tool(
                    name="competitor_price_aggregator",
                    payload=CompetitorPriceAggregationInput(
                        current_price=request.product.current_price,
                        observations=observations,
                    ),
                    output_model=CompetitorPriceAggregationOutput,
                    context=context,
                )
            except ToolInvocationError:
                output = CompetitorAnalysisOutput(
                    status=AgentStatus.PARTIAL,
                    confidence=0,
                    summary="Competitor prices could not be aggregated safely.",
                    warnings=["The competitor aggregation tool failed or exceeded its budget."],
                )
                return await self._finalize(output, request, context)
            median_price = analysis.median_price
            index = analysis.price_index
            position = analysis.position
            lowest_price = analysis.lowest_price
            highest_price = analysis.highest_price
            active_promotions = analysis.active_promotions
        else:
            median_price = Decimal(median(prices))
            index = float(request.product.current_price / median_price)
            position = (
                CompetitivePosition.ABOVE_MARKET
                if index > 1.03
                else CompetitivePosition.BELOW_MARKET
                if index < 0.97
                else CompetitivePosition.AT_MARKET
            )
            lowest_price = min(prices)
            highest_price = max(prices)
            active_promotions = sum(item.promotion is not None for item in observations)
        evidence = [
            self._evidence(
                index=index_number,
                claim=f"Observed {item.competitor} price",
                value=float(item.price),
                provenance=item.provenance,
            )
            for index_number, item in enumerate(observations, start=1)
        ]
        output = CompetitorAnalysisOutput(
            status=AgentStatus.SUCCESS,
            confidence=min(1.0, len(observations) / 5),
            summary=f"The current price is {position.value.replace('_', ' ')}.",
            evidence=evidence,
            median_price=median_price,
            lowest_price=lowest_price,
            highest_price=highest_price,
            price_index=index,
            position=position,
            active_promotions=active_promotions,
        )
        return await self._finalize(output, request, context)
