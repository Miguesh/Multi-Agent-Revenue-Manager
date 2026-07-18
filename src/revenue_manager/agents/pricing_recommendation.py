"""Fail-closed, deterministic pricing recommendation agent."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    EvidenceItem,
    GuardrailCheck,
    GuardrailStatus,
    PricingAction,
    PricingCandidate,
    PricingRecommendationInput,
    PricingRecommendationOutput,
)
from revenue_manager.application.tool_models import PricingGuardrailInput, PricingGuardrailOutput
from revenue_manager.application.tooling import ToolInvocationError
from revenue_manager.domain.pricing import (
    InvalidPricingPolicyError,
    candidate_prices,
    effective_price_bounds,
    forecast_units,
    gross_margin_rate,
)

_CENT = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _change_rate(current: Decimal, expected: Decimal) -> float | None:
    return None if current == 0 else float((expected - current) / abs(current))


class PricingRecommendationAgent(
    BaseAgent[PricingRecommendationInput, PricingRecommendationOutput]
):
    """Optimize contribution only within explicit business guardrails."""

    declaration = declaration_for(AgentName.PRICING_RECOMMENDATION)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, payload: PricingRecommendationInput, context: AgentExecutionContext
    ) -> PricingRecommendationOutput:
        request = payload.request
        demand = payload.demand_analysis
        evidence = [
            *payload.market_research.evidence,
            *payload.competitor_analysis.evidence,
            *demand.evidence,
            *payload.review_analysis.evidence,
        ]
        if (
            demand.status is AgentStatus.FAILED
            or not demand.reliable
            or demand.elasticity is None
            or demand.baseline_units is None
        ):
            return await self._fail_closed(
                payload,
                context,
                reason="Reliable demand elasticity is required before changing price.",
                evidence=evidence,
                checks=[
                    GuardrailCheck(
                        name="reliable_demand",
                        status=GuardrailStatus.FAILED,
                        detail="Demand analysis did not meet the reliability threshold.",
                    )
                ],
            )

        product = request.product
        constraints = request.constraints
        try:
            bounds = effective_price_bounds(
                current_price=product.current_price,
                unit_cost=product.unit_cost,
                floor_price=constraints.floor_price,
                ceiling_price=constraints.ceiling_price,
                minimum_margin_rate=constraints.minimum_margin_rate,
                max_price_change_rate=constraints.max_price_change_rate,
                increment=constraints.price_increment,
            )
        except InvalidPricingPolicyError as exc:
            return await self._fail_closed(
                payload,
                context,
                reason="Pricing guardrails leave no feasible recommendation.",
                evidence=evidence,
                checks=[
                    GuardrailCheck(
                        name="feasible_price_range",
                        status=GuardrailStatus.FAILED,
                        detail=str(exc),
                    )
                ],
            )

        anchors: list[Decimal] = []
        if payload.competitor_analysis.median_price is not None:
            anchors.append(payload.competitor_analysis.median_price)
        if demand.elasticity < -1 and product.unit_cost > 0:
            anchors.append(
                Decimal(str(demand.elasticity))
                * product.unit_cost
                / Decimal(str(demand.elasticity + 1))
            )
        prices = candidate_prices(
            bounds,
            current_price=product.current_price,
            increment=constraints.price_increment,
            anchors=anchors,
        )
        demand_multiplier = max(
            0.5,
            min(
                1.5,
                payload.market_research.demand_multiplier
                * (1 + payload.review_analysis.sentiment_score * 0.03),
            ),
        )
        scenarios: list[PricingCandidate] = []
        for price in prices:
            units = forecast_units(
                baseline_units=demand.baseline_units,
                baseline_price=product.current_price,
                candidate_price=price,
                elasticity=demand.elasticity,
                demand_multiplier=demand_multiplier,
            )
            units_decimal = Decimal(str(units))
            scenarios.append(
                PricingCandidate(
                    price=price,
                    forecast_units=units,
                    expected_revenue=_money(price * units_decimal),
                    expected_contribution=_money((price - product.unit_cost) * units_decimal),
                    margin_rate=gross_margin_rate(price, product.unit_cost),
                )
            )
        chosen = min(
            scenarios,
            key=lambda candidate: (
                -candidate.expected_contribution,
                abs(candidate.price - product.current_price),
                candidate.price,
            ),
        )
        baseline_units = forecast_units(
            baseline_units=demand.baseline_units,
            baseline_price=product.current_price,
            candidate_price=product.current_price,
            elasticity=demand.elasticity,
            demand_multiplier=demand_multiplier,
        )
        baseline_units_decimal = Decimal(str(baseline_units))
        baseline_revenue = _money(product.current_price * baseline_units_decimal)
        baseline_contribution = _money(
            (product.current_price - product.unit_cost) * baseline_units_decimal
        )
        if self.tool_executor is not None:
            try:
                validation = await self._invoke_tool(
                    name="pricing_guardrail_validator",
                    payload=PricingGuardrailInput(
                        current_price=product.current_price,
                        candidate_price=chosen.price,
                        unit_cost=product.unit_cost,
                        constraints=constraints,
                        demand_reliable=demand.reliable,
                    ),
                    output_model=PricingGuardrailOutput,
                    context=context,
                )
            except ToolInvocationError:
                return await self._fail_closed(
                    payload,
                    context,
                    reason="The pricing guardrail tool failed or exceeded its budget.",
                    evidence=evidence,
                    checks=[
                        GuardrailCheck(
                            name="pricing_tool_execution",
                            status=GuardrailStatus.FAILED,
                            detail="Guardrail validation did not complete.",
                        )
                    ],
                )
            checks = validation.checks
            guardrails_passed = validation.guardrails_passed
        else:
            absolute_change = abs(chosen.price - product.current_price) / product.current_price
            checks = [
                GuardrailCheck(
                    name="reliable_demand",
                    status=GuardrailStatus.PASSED,
                    detail="Demand elasticity passed reliability checks.",
                ),
                GuardrailCheck(
                    name="effective_price_bounds",
                    status=(
                        GuardrailStatus.PASSED
                        if bounds.lower <= chosen.price <= bounds.upper
                        else GuardrailStatus.FAILED
                    ),
                    detail=f"Allowed range is {bounds.lower} to {bounds.upper}.",
                ),
                GuardrailCheck(
                    name="minimum_margin",
                    status=(
                        GuardrailStatus.PASSED
                        if chosen.margin_rate >= constraints.minimum_margin_rate
                        else GuardrailStatus.FAILED
                    ),
                    detail=f"Recommended margin is {chosen.margin_rate:.2%}.",
                ),
                GuardrailCheck(
                    name="maximum_price_change",
                    status=(
                        GuardrailStatus.PASSED
                        if float(absolute_change) <= constraints.max_price_change_rate + 1e-12
                        else GuardrailStatus.FAILED
                    ),
                    detail=f"Absolute price change is {float(absolute_change):.2%}.",
                ),
            ]
            guardrails_passed = all(check.status is GuardrailStatus.PASSED for check in checks)
        if not guardrails_passed:
            return await self._fail_closed(
                payload,
                context,
                reason="A computed recommendation failed a pricing guardrail.",
                evidence=evidence,
                checks=checks,
            )

        action = (
            PricingAction.INCREASE
            if chosen.price > product.current_price
            else PricingAction.DECREASE
            if chosen.price < product.current_price
            else PricingAction.HOLD
        )
        upstream_warnings = [
            f"{output.agent.value} returned {output.status.value}."
            for output in (
                payload.market_research,
                payload.competitor_analysis,
                payload.review_analysis,
            )
            if output.status is not AgentStatus.SUCCESS
        ]
        confidence = min(
            1.0,
            0.70 * demand.confidence
            + 0.10 * payload.market_research.confidence
            + 0.10 * payload.competitor_analysis.confidence
            + 0.10 * payload.review_analysis.confidence,
        )
        output = PricingRecommendationOutput(
            status=AgentStatus.SUCCESS,
            confidence=confidence,
            summary=f"Recommend {action.value} at {chosen.price} {product.currency}.",
            warnings=upstream_warnings,
            evidence=evidence,
            action=action,
            current_price=product.current_price,
            recommended_price=chosen.price,
            baseline_units=baseline_units,
            forecast_units=chosen.forecast_units,
            baseline_revenue=baseline_revenue,
            expected_revenue=chosen.expected_revenue,
            baseline_contribution=baseline_contribution,
            expected_contribution=chosen.expected_contribution,
            expected_revenue_change_rate=_change_rate(baseline_revenue, chosen.expected_revenue),
            expected_contribution_change_rate=_change_rate(
                baseline_contribution, chosen.expected_contribution
            ),
            guardrails_passed=True,
            candidates=scenarios,
            guardrails=checks,
            rationale=[
                "The selected candidate maximizes expected contribution among feasible prices.",
                "Demand estimates use the validated constant-elasticity curve.",
                "External signals adjust demand but cannot bypass pricing constraints.",
            ],
        )
        return await self._finalize(output, request, context)

    async def _fail_closed(
        self,
        payload: PricingRecommendationInput,
        context: AgentExecutionContext,
        *,
        reason: str,
        evidence: list[EvidenceItem],
        checks: list[GuardrailCheck],
    ) -> PricingRecommendationOutput:
        product = payload.request.product
        output = PricingRecommendationOutput(
            status=AgentStatus.FAILED,
            confidence=0.0,
            summary="Price change withheld because required safety evidence is unavailable.",
            warnings=[reason],
            evidence=evidence,
            action=PricingAction.HOLD,
            current_price=product.current_price,
            recommended_price=product.current_price,
            baseline_units=payload.demand_analysis.baseline_units,
            forecast_units=payload.demand_analysis.baseline_units,
            guardrails_passed=False,
            guardrails=checks,
            rationale=["Fail-closed policy retained the current price."],
        )
        return await self._finalize(output, payload.request, context)
