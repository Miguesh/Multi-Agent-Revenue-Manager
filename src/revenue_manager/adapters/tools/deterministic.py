"""In-process tool implementations over immutable request snapshots."""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from statistics import median
from typing import cast

from revenue_manager.application.agent_catalog import DECLARED_TOOL_NAMES
from revenue_manager.application.models import (
    AgentExecutionContext,
    CompetitivePosition,
    GuardrailCheck,
    GuardrailStatus,
    MarketTrend,
    PricingAction,
)
from revenue_manager.application.ports import AnyToolPort
from revenue_manager.application.tool_models import (
    CompetitorPriceAggregationInput,
    CompetitorPriceAggregationOutput,
    DemandElasticityInput,
    DemandElasticityOutput,
    ExecutiveResultValidationInput,
    ExecutiveResultValidationOutput,
    MarketSignalAggregationInput,
    MarketSignalAggregationOutput,
    PricingGuardrailInput,
    PricingGuardrailOutput,
    ReviewSignalInput,
    ReviewSignalOutput,
)
from revenue_manager.application.tooling import ToolConfigurationError, ToolRegistry
from revenue_manager.domain.demand import estimate_price_elasticity
from revenue_manager.domain.pricing import (
    InvalidPricingPolicyError,
    effective_price_bounds,
    gross_margin_rate,
)

_POSITIVE_WORDS = frozenset(
    {"excellent", "great", "love", "fast", "reliable", "easy", "quality", "value"}
)
_NEGATIVE_WORDS = frozenset(
    {"bad", "poor", "slow", "broken", "difficult", "expensive", "late", "refund"}
)
_THEMES: dict[str, frozenset[str]] = {
    "price": frozenset({"price", "cost", "cheap", "expensive", "value"}),
    "quality": frozenset({"quality", "durable", "broken", "reliable"}),
    "delivery": frozenset({"delivery", "shipping", "late", "fast"}),
    "service": frozenset({"service", "support", "refund", "help"}),
    "usability": frozenset({"easy", "difficult", "simple", "use"}),
}


class MarketSignalAggregator:
    name = "market_signal_aggregator"
    input_model = MarketSignalAggregationInput
    output_model = MarketSignalAggregationOutput

    async def invoke(
        self, payload: MarketSignalAggregationInput, context: AgentExecutionContext
    ) -> MarketSignalAggregationOutput:
        del context
        total_weight = sum(signal.confidence for signal in payload.signals)
        weighted_impact = (
            sum(signal.impact_score * signal.confidence for signal in payload.signals)
            / total_weight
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
        return MarketSignalAggregationOutput(
            weighted_impact=weighted_impact,
            trend=trend,
            demand_multiplier=max(0.5, min(1.5, 1.0 + weighted_impact * 0.15)),
            confidence=min(1.0, total_weight / len(payload.signals)),
            signal_count=len(payload.signals),
        )


class CompetitorPriceAggregator:
    name = "competitor_price_aggregator"
    input_model = CompetitorPriceAggregationInput
    output_model = CompetitorPriceAggregationOutput

    async def invoke(
        self, payload: CompetitorPriceAggregationInput, context: AgentExecutionContext
    ) -> CompetitorPriceAggregationOutput:
        del context
        prices = [observation.price for observation in payload.observations]
        median_price = Decimal(median(prices))
        price_index = float(payload.current_price / median_price)
        position = (
            CompetitivePosition.ABOVE_MARKET
            if price_index > 1.03
            else CompetitivePosition.BELOW_MARKET
            if price_index < 0.97
            else CompetitivePosition.AT_MARKET
        )
        return CompetitorPriceAggregationOutput(
            median_price=median_price,
            lowest_price=min(prices),
            highest_price=max(prices),
            price_index=price_index,
            position=position,
            active_promotions=sum(
                observation.promotion is not None for observation in payload.observations
            ),
            observation_count=len(payload.observations),
        )


class DemandElasticityCalculator:
    name = "demand_elasticity_calculator"
    input_model = DemandElasticityInput
    output_model = DemandElasticityOutput

    async def invoke(
        self, payload: DemandElasticityInput, context: AgentExecutionContext
    ) -> DemandElasticityOutput:
        del context
        observations = [
            item for item in payload.observations if not item.stockout and item.units_sold > 0
        ]
        estimate = estimate_price_elasticity(
            (float(item.price), item.units_sold) for item in observations
        )
        if estimate is None:
            return DemandElasticityOutput(
                estimate_available=False,
                sample_size=len(observations),
                confidence=0,
                warnings=[
                    "At least three positive, non-stockout observations at two prices are required."
                ],
            )

        reliable = estimate.elasticity < -0.05 and estimate.r_squared >= 0.20
        confidence = min(
            1.0,
            0.55 * estimate.r_squared + 0.45 * min(1.0, estimate.sample_size / 10),
        )
        warnings: list[str] = []
        if estimate.elasticity >= -0.05:
            warnings.append("Estimated elasticity is non-negative or too close to zero.")
        if estimate.r_squared < 0.20:
            warnings.append("Price explains little of the observed demand variance.")
        return DemandElasticityOutput(
            estimate_available=True,
            elasticity=estimate.elasticity,
            r_squared=estimate.r_squared,
            baseline_units=estimate.predict_units(float(payload.current_price)),
            sample_size=estimate.sample_size,
            reliable=reliable,
            confidence=confidence if reliable else min(confidence, 0.49),
            warnings=warnings,
        )


class ReviewSignalAnalyzer:
    name = "review_signal_analyzer"
    input_model = ReviewSignalInput
    output_model = ReviewSignalOutput

    async def invoke(
        self, payload: ReviewSignalInput, context: AgentExecutionContext
    ) -> ReviewSignalOutput:
        del context
        positive_count = 0
        negative_count = 0
        positive_themes: Counter[str] = Counter()
        negative_themes: Counter[str] = Counter()
        for review in payload.reviews:
            tokens = set(re.findall(r"[a-z]+", review.text.lower()))
            positive_count += len(tokens & _POSITIVE_WORDS)
            negative_count += len(tokens & _NEGATIVE_WORDS)
            target = (
                positive_themes
                if review.rating >= 4
                else negative_themes
                if review.rating <= 2
                else None
            )
            if target is not None:
                for theme, keywords in _THEMES.items():
                    if tokens & keywords:
                        target[theme] += 1

        rating_sentiment = sum((review.rating - 3) / 2 for review in payload.reviews) / len(
            payload.reviews
        )
        keyword_total = positive_count + negative_count
        text_sentiment = (positive_count - negative_count) / keyword_total if keyword_total else 0.0
        sentiment = max(-1.0, min(1.0, 0.7 * rating_sentiment + 0.3 * text_sentiment))
        return ReviewSignalOutput(
            average_rating=sum(review.rating for review in payload.reviews) / len(payload.reviews),
            sentiment_score=sentiment,
            review_count=len(payload.reviews),
            positive_themes=[theme for theme, _ in positive_themes.most_common(3)],
            negative_themes=[theme for theme, _ in negative_themes.most_common(3)],
            confidence=min(1.0, len(payload.reviews) / 20),
        )


class PricingGuardrailValidator:
    name = "pricing_guardrail_validator"
    input_model = PricingGuardrailInput
    output_model = PricingGuardrailOutput

    async def invoke(
        self, payload: PricingGuardrailInput, context: AgentExecutionContext
    ) -> PricingGuardrailOutput:
        del context
        try:
            bounds = effective_price_bounds(
                current_price=payload.current_price,
                unit_cost=payload.unit_cost,
                floor_price=payload.constraints.floor_price,
                ceiling_price=payload.constraints.ceiling_price,
                minimum_margin_rate=payload.constraints.minimum_margin_rate,
                max_price_change_rate=payload.constraints.max_price_change_rate,
                increment=payload.constraints.price_increment,
            )
        except InvalidPricingPolicyError as exc:
            return PricingGuardrailOutput(
                guardrails_passed=False,
                checks=[
                    GuardrailCheck(
                        name="feasible_price_range",
                        status=GuardrailStatus.FAILED,
                        detail=str(exc),
                    )
                ],
            )

        margin = gross_margin_rate(payload.candidate_price, payload.unit_cost)
        change = abs(payload.candidate_price - payload.current_price) / payload.current_price
        checks = [
            GuardrailCheck(
                name="reliable_demand",
                status=(
                    GuardrailStatus.PASSED if payload.demand_reliable else GuardrailStatus.FAILED
                ),
                detail=(
                    "Demand elasticity passed reliability checks."
                    if payload.demand_reliable
                    else "Demand elasticity did not pass reliability checks."
                ),
            ),
            GuardrailCheck(
                name="effective_price_bounds",
                status=(
                    GuardrailStatus.PASSED
                    if bounds.lower <= payload.candidate_price <= bounds.upper
                    else GuardrailStatus.FAILED
                ),
                detail=f"Allowed range is {bounds.lower} to {bounds.upper}.",
            ),
            GuardrailCheck(
                name="minimum_margin",
                status=(
                    GuardrailStatus.PASSED
                    if margin >= payload.constraints.minimum_margin_rate
                    else GuardrailStatus.FAILED
                ),
                detail=f"Recommended margin is {margin:.2%}.",
            ),
            GuardrailCheck(
                name="maximum_price_change",
                status=(
                    GuardrailStatus.PASSED
                    if float(change) <= payload.constraints.max_price_change_rate + 1e-12
                    else GuardrailStatus.FAILED
                ),
                detail=f"Absolute price change is {float(change):.2%}.",
            ),
        ]
        return PricingGuardrailOutput(
            guardrails_passed=all(check.status is GuardrailStatus.PASSED for check in checks),
            checks=checks,
        )


class ExecutiveResultValidator:
    name = "executive_result_validator"
    input_model = ExecutiveResultValidationInput
    output_model = ExecutiveResultValidationOutput

    async def invoke(
        self, payload: ExecutiveResultValidationInput, context: AgentExecutionContext
    ) -> ExecutiveResultValidationOutput:
        del context
        pricing = payload.pricing
        expected_action = (
            PricingAction.INCREASE
            if pricing.recommended_price > pricing.current_price
            else PricingAction.DECREASE
            if pricing.recommended_price < pricing.current_price
            else PricingAction.HOLD
        )
        issues: list[str] = []
        if pricing.action is not expected_action:
            issues.append("Pricing action does not match the validated price delta.")
        if not pricing.guardrails_passed:
            issues.append("Pricing guardrails did not pass.")
        if any(check.status is not GuardrailStatus.PASSED for check in pricing.guardrails):
            issues.append("At least one structured pricing guardrail is not passed.")
        valid = not issues
        return ExecutiveResultValidationOutput(
            valid=valid,
            issues=issues,
            headline=(
                f"{pricing.action.value.title()} price to {pricing.recommended_price} "
                f"{payload.currency}"
                if valid
                else "Hold current price pending validated evidence"
            ),
            recommendation=(
                pricing.summary
                if valid
                else "Do not change price; inspect failed consistency checks first."
            ),
        )


def build_default_tool_registry(*, timeout_seconds: float = 2.0) -> ToolRegistry:
    """Return the complete no-network production tool registry."""

    registry = ToolRegistry(
        [
            cast(AnyToolPort, MarketSignalAggregator()),
            cast(AnyToolPort, CompetitorPriceAggregator()),
            cast(AnyToolPort, DemandElasticityCalculator()),
            cast(AnyToolPort, ReviewSignalAnalyzer()),
            cast(AnyToolPort, PricingGuardrailValidator()),
            cast(AnyToolPort, ExecutiveResultValidator()),
        ],
        timeout_seconds=timeout_seconds,
    )
    if registry.names != DECLARED_TOOL_NAMES:
        missing = DECLARED_TOOL_NAMES - registry.names
        undeclared = registry.names - DECLARED_TOOL_NAMES
        raise ToolConfigurationError(
            "default tool registry does not match agent declarations "
            f"(missing={sorted(missing)}, undeclared={sorted(undeclared)})"
        )
    return registry


__all__ = [
    "CompetitorPriceAggregator",
    "DemandElasticityCalculator",
    "ExecutiveResultValidator",
    "MarketSignalAggregator",
    "PricingGuardrailValidator",
    "ReviewSignalAnalyzer",
    "build_default_tool_registry",
]
