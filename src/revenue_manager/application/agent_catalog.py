"""Single source of truth for independently deployable agent capabilities."""

from __future__ import annotations

from dataclasses import dataclass

from revenue_manager.application.models import (
    AgentName,
    AgentOutput,
    CompetitorAnalysisOutput,
    DemandAnalysisOutput,
    ExecutiveSummaryOutput,
    MarketResearchOutput,
    PricingRecommendationOutput,
    ReviewAnalysisOutput,
)


@dataclass(frozen=True, slots=True)
class AgentDeclaration:
    """Stable metadata shared by runtime wiring and the public catalog."""

    name: AgentName
    responsibility: str
    memory_scope: str
    supported_tools: frozenset[str]
    output_model: type[AgentOutput]


AGENT_DECLARATIONS: tuple[AgentDeclaration, ...] = (
    AgentDeclaration(
        name=AgentName.MARKET_RESEARCH,
        responsibility="Aggregate supplied market signals relevant to price positioning.",
        memory_scope="Tenant/product-scoped market evidence and source provenance.",
        supported_tools=frozenset({"market_signal_aggregator"}),
        output_model=MarketResearchOutput,
    ),
    AgentDeclaration(
        name=AgentName.COMPETITOR_ANALYSIS,
        responsibility="Compare supplied competitor prices and promotion observations.",
        memory_scope="Tenant/product-scoped competitor observations.",
        supported_tools=frozenset({"competitor_price_aggregator"}),
        output_model=CompetitorAnalysisOutput,
    ),
    AgentDeclaration(
        name=AgentName.DEMAND_ANALYSIS,
        responsibility="Estimate demand behavior and price sensitivity from supplied history.",
        memory_scope="Tenant/product-scoped demand series and derived features.",
        supported_tools=frozenset({"demand_elasticity_calculator"}),
        output_model=DemandAnalysisOutput,
    ),
    AgentDeclaration(
        name=AgentName.REVIEW_ANALYSIS,
        responsibility="Extract sentiment and product-perception themes from supplied reviews.",
        memory_scope="Tenant/product-scoped review evidence and themes.",
        supported_tools=frozenset({"review_signal_analyzer"}),
        output_model=ReviewAnalysisOutput,
    ),
    AgentDeclaration(
        name=AgentName.PRICING_RECOMMENDATION,
        responsibility="Recommend a price only after deterministic guardrail validation.",
        memory_scope="Tenant/product-scoped validated upstream outputs and recommendation.",
        supported_tools=frozenset({"pricing_guardrail_validator"}),
        output_model=PricingRecommendationOutput,
    ),
    AgentDeclaration(
        name=AgentName.EXECUTIVE_SUMMARY,
        responsibility="Synthesize validated results without changing pricing facts.",
        memory_scope="Tenant/product-scoped validated recommendation and evidence.",
        supported_tools=frozenset({"executive_result_validator"}),
        output_model=ExecutiveSummaryOutput,
    ),
)

DECLARATIONS_BY_NAME = {declaration.name: declaration for declaration in AGENT_DECLARATIONS}
DECLARED_TOOL_NAMES = frozenset(
    tool_name for declaration in AGENT_DECLARATIONS for tool_name in declaration.supported_tools
)


def declaration_for(name: AgentName) -> AgentDeclaration:
    """Return the declaration for one known agent."""

    return DECLARATIONS_BY_NAME[name]


__all__ = [
    "AGENT_DECLARATIONS",
    "DECLARATIONS_BY_NAME",
    "DECLARED_TOOL_NAMES",
    "AgentDeclaration",
    "declaration_for",
]
