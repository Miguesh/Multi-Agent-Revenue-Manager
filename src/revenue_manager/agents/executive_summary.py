"""Executive synthesis agent constrained to validated upstream facts."""

from __future__ import annotations

import re

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    ExecutiveNarrative,
    ExecutiveSummaryInput,
    ExecutiveSummaryOutput,
    PricingRecommendationOutput,
)
from revenue_manager.application.tool_models import (
    ExecutiveResultValidationInput,
    ExecutiveResultValidationOutput,
)
from revenue_manager.application.tooling import ToolInvocationError


class ExecutiveSummaryAgent(BaseAgent[ExecutiveSummaryInput, ExecutiveSummaryOutput]):
    """Explain validated outputs without creating new pricing facts."""

    declaration = declaration_for(AgentName.EXECUTIVE_SUMMARY)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, payload: ExecutiveSummaryInput, context: AgentExecutionContext
    ) -> ExecutiveSummaryOutput:
        request = payload.request
        pricing = payload.pricing_recommendation
        risks = [
            warning
            for output in (
                payload.market_research,
                payload.competitor_analysis,
                payload.demand_analysis,
                payload.review_analysis,
                pricing,
            )
            for warning in output.warnings
        ]
        if self.tool_executor is not None:
            try:
                validation = await self._invoke_tool(
                    name="executive_result_validator",
                    payload=ExecutiveResultValidationInput(
                        pricing=pricing,
                        currency=request.product.currency,
                    ),
                    output_model=ExecutiveResultValidationOutput,
                    context=context,
                )
            except ToolInvocationError:
                output = ExecutiveSummaryOutput(
                    status=AgentStatus.FAILED,
                    confidence=0,
                    summary="Executive consistency validation failed safely.",
                    warnings=[
                        *risks,
                        "The executive validation tool failed or exceeded its budget.",
                    ],
                    evidence=pricing.evidence,
                    headline="Hold current price pending validated evidence",
                    recommendation="Do not change price; inspect the failed run first.",
                    risks=[
                        *risks,
                        "Validated executive synthesis is unavailable.",
                    ],
                    next_actions=["Inspect the run trace before retrying."],
                    guardrails_passed=False,
                )
                return await self._finalize(output, request, context)
            if not validation.valid:
                output = ExecutiveSummaryOutput(
                    status=AgentStatus.FAILED,
                    confidence=0,
                    summary=validation.headline,
                    warnings=[*risks, *validation.issues],
                    evidence=pricing.evidence,
                    headline=validation.headline,
                    recommendation=validation.recommendation,
                    risks=[*risks, *validation.issues],
                    next_actions=["Inspect structured consistency checks before retrying."],
                    guardrails_passed=False,
                )
                return await self._finalize(output, request, context)
            headline = validation.headline
            recommendation = validation.recommendation
        else:
            headline = (
                f"{pricing.action.value.title()} price to {pricing.recommended_price} "
                f"{request.product.currency}"
                if pricing.guardrails_passed
                else "Hold current price pending better evidence"
            )
            recommendation = (
                pricing.summary
                if pricing.guardrails_passed
                else "Do not change price; resolve failed safety checks first."
            )
        findings = [
            payload.market_research.summary,
            payload.competitor_analysis.summary,
            payload.demand_analysis.summary,
            payload.review_analysis.summary,
        ]
        next_actions = (
            ["Review and approve the advisory recommendation; this service cannot publish prices."]
            if pricing.guardrails_passed
            else ["Collect reliable demand observations before another pricing run."]
        )
        model_enhanced = False
        model_narrative: str | None = None
        if self.model is not None and self.model.is_configured:
            try:
                narrative = await self.model.generate(
                    system_prompt=(
                        "Write one concise optional narrative using only the supplied validated "
                        "facts. Preserve the exact price and currency. Do not introduce numbers, "
                        "claims, actions, or recommendations."
                    ),
                    user_prompt="Create one decision-support paragraph for a human reviewer.",
                    response_model=ExecutiveNarrative,
                    context={
                        "headline": headline,
                        "recommendation": recommendation,
                        "key_findings": "\n".join(findings),
                        "risks": "\n".join(risks),
                        "next_actions": "\n".join(next_actions),
                        "action": pricing.action.value,
                        "current_price": str(pricing.current_price),
                        "recommended_price": str(pricing.recommended_price),
                        "currency": request.product.currency,
                    },
                )
                trusted_text = "\n".join(
                    [
                        headline,
                        recommendation,
                        *findings,
                        *risks,
                        *next_actions,
                        pricing.action.value,
                        str(pricing.current_price),
                        str(pricing.recommended_price),
                        request.product.currency,
                    ]
                )
                _validate_optional_narrative(
                    narrative.narrative,
                    trusted_text,
                    pricing,
                    request.product.currency,
                )
                model_narrative = narrative.narrative
                model_enhanced = True
            except Exception:
                risks.append(
                    "Optional model enhancement failed validation; deterministic fields "
                    "were retained."
                )

        output = ExecutiveSummaryOutput(
            status=AgentStatus.SUCCESS,
            confidence=pricing.confidence,
            summary=headline,
            warnings=risks,
            evidence=pricing.evidence,
            model_enhanced=model_enhanced,
            headline=headline,
            recommendation=recommendation,
            key_findings=findings,
            risks=risks,
            next_actions=next_actions,
            guardrails_passed=pricing.guardrails_passed,
            model_narrative=model_narrative,
        )
        return await self._finalize(output, request, context)


_NUMBER_TOKEN = re.compile(r"(?<![\w.])[+-]?\d+(?:[.,]\d+)?%?")


def _validate_optional_narrative(
    narrative: str,
    trusted_text: str,
    pricing: PricingRecommendationOutput,
    currency: str,
) -> None:
    """Reject prose that introduces numbers or drops the exact approved scenario anchor."""

    trusted_numbers = set(_NUMBER_TOKEN.findall(trusted_text))
    unknown_numbers = set(_NUMBER_TOKEN.findall(narrative)) - trusted_numbers
    if unknown_numbers:
        raise ValueError("model narrative introduced an untrusted numeric claim")

    recommended_price = str(pricing.recommended_price)
    if recommended_price not in narrative:
        raise ValueError("model narrative omitted the validated price anchor")
    if currency not in narrative or pricing.action.value not in narrative.casefold():
        raise ValueError("model narrative contradicted the validated action or currency")
