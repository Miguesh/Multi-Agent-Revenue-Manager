"""Deterministic market-signal aggregation agent."""

from __future__ import annotations

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    MarketResearchOutput,
    MarketTrend,
    OptimizationRequest,
)
from revenue_manager.application.tool_models import (
    MarketSignalAggregationInput,
    MarketSignalAggregationOutput,
)
from revenue_manager.application.tooling import ToolInvocationError


class MarketResearchAgent(BaseAgent[OptimizationRequest, MarketResearchOutput]):
    """Aggregate sourced, normalized market signals."""

    declaration = declaration_for(AgentName.MARKET_RESEARCH)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, request: OptimizationRequest, context: AgentExecutionContext
    ) -> MarketResearchOutput:
        signals = request.market_signals
        if not signals:
            output = MarketResearchOutput(
                status=AgentStatus.PARTIAL,
                confidence=0.0,
                summary="No market signals were supplied; a neutral market assumption was used.",
                warnings=["Market intelligence is unavailable or stale."],
            )
            return await self._finalize(output, request, context)

        if self.tool_executor is not None:
            try:
                analysis = await self._invoke_tool(
                    name="market_signal_aggregator",
                    payload=MarketSignalAggregationInput(signals=signals),
                    output_model=MarketSignalAggregationOutput,
                    context=context,
                )
            except ToolInvocationError:
                output = MarketResearchOutput(
                    status=AgentStatus.PARTIAL,
                    confidence=0,
                    summary="Market signals could not be aggregated safely.",
                    warnings=["The market aggregation tool failed or exceeded its budget."],
                )
                return await self._finalize(output, request, context)
            weighted_impact = analysis.weighted_impact
            trend = analysis.trend
            demand_multiplier = analysis.demand_multiplier
            confidence = analysis.confidence
        else:
            total_weight = sum(signal.confidence for signal in signals)
            weighted_impact = (
                sum(signal.impact_score * signal.confidence for signal in signals) / total_weight
                if total_weight
                else 0.0
            )
            weighted_impact = max(-1.0, min(1.0, weighted_impact))
            trend = (
                MarketTrend.GROWING
                if weighted_impact > 0.10
                else MarketTrend.DECLINING
                if weighted_impact < -0.10
                else MarketTrend.STABLE
            )
            demand_multiplier = max(0.5, min(1.5, 1.0 + weighted_impact * 0.15))
            confidence = min(1.0, total_weight / len(signals))
        evidence = [
            self._evidence(
                index=index,
                claim=f"Market signal: {signal.name}",
                value=signal.impact_score,
                provenance=signal.provenance,
            )
            for index, signal in enumerate(signals, start=1)
        ]
        output = MarketResearchOutput(
            status=AgentStatus.SUCCESS,
            confidence=confidence,
            summary=f"Market conditions are {trend.value} across {len(signals)} sourced signals.",
            evidence=evidence,
            trend=trend,
            weighted_impact=weighted_impact,
            demand_multiplier=demand_multiplier,
            signal_count=len(signals),
        )
        return await self._finalize(output, request, context)
