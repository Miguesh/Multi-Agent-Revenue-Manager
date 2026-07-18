"""Demand elasticity analysis agent."""

from __future__ import annotations

from revenue_manager.agents.base import BaseAgent
from revenue_manager.application.agent_catalog import declaration_for
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentName,
    AgentStatus,
    DemandAnalysisOutput,
    OptimizationRequest,
)
from revenue_manager.application.tool_models import DemandElasticityInput, DemandElasticityOutput
from revenue_manager.application.tooling import ToolInvocationError
from revenue_manager.domain.demand import estimate_price_elasticity


class DemandAnalysisAgent(BaseAgent[OptimizationRequest, DemandAnalysisOutput]):
    """Estimate a transparent log-log demand curve from observed sales."""

    declaration = declaration_for(AgentName.DEMAND_ANALYSIS)
    name = declaration.name.value
    supported_tools = declaration.supported_tools

    async def run(
        self, request: OptimizationRequest, context: AgentExecutionContext
    ) -> DemandAnalysisOutput:
        observations = [
            item for item in request.demand_history if not item.stockout and item.units_sold > 0
        ]
        evidence = [
            self._evidence(
                index=index,
                claim="Observed price and unconstrained demand",
                value={"price": float(item.price), "units_sold": item.units_sold},
                provenance=item.provenance,
            )
            for index, item in enumerate(observations, start=1)
        ]
        if self.tool_executor is not None:
            try:
                analysis = await self._invoke_tool(
                    name="demand_elasticity_calculator",
                    payload=DemandElasticityInput(
                        current_price=request.product.current_price,
                        observations=request.demand_history,
                    ),
                    output_model=DemandElasticityOutput,
                    context=context,
                )
            except ToolInvocationError:
                output = DemandAnalysisOutput(
                    status=AgentStatus.FAILED,
                    confidence=0,
                    summary="Demand elasticity could not be calculated safely.",
                    warnings=["The demand calculation tool failed or exceeded its budget."],
                    evidence=evidence,
                    sample_size=len(observations),
                )
                return await self._finalize(output, request, context)
        else:
            estimate = estimate_price_elasticity(
                (float(item.price), item.units_sold) for item in observations
            )
            if estimate is None:
                analysis = DemandElasticityOutput(
                    estimate_available=False,
                    sample_size=len(observations),
                    confidence=0,
                    warnings=[
                        "At least three positive, non-stockout observations at two prices "
                        "are required."
                    ],
                )
            else:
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
                analysis = DemandElasticityOutput(
                    estimate_available=True,
                    elasticity=estimate.elasticity,
                    r_squared=estimate.r_squared,
                    baseline_units=estimate.predict_units(float(request.product.current_price)),
                    sample_size=estimate.sample_size,
                    reliable=reliable,
                    confidence=confidence if reliable else min(confidence, 0.49),
                    warnings=warnings,
                )

        if not analysis.estimate_available:
            output = DemandAnalysisOutput(
                status=AgentStatus.FAILED,
                confidence=0.0,
                summary="Demand elasticity could not be estimated.",
                warnings=analysis.warnings,
                evidence=evidence,
                sample_size=analysis.sample_size,
            )
            return await self._finalize(output, request, context)

        elasticity = analysis.elasticity
        r_squared = analysis.r_squared
        if elasticity is None or r_squared is None or analysis.baseline_units is None:
            output = DemandAnalysisOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Demand tool returned an incomplete estimate.",
                warnings=["Demand evidence was rejected at the typed agent boundary."],
                evidence=evidence,
                sample_size=analysis.sample_size,
            )
            return await self._finalize(output, request, context)
        output = DemandAnalysisOutput(
            status=AgentStatus.SUCCESS if analysis.reliable else AgentStatus.PARTIAL,
            confidence=analysis.confidence,
            summary=(
                f"Estimated price elasticity is {elasticity:.2f} "
                f"from {analysis.sample_size} observations."
            ),
            warnings=analysis.warnings,
            evidence=evidence,
            elasticity=elasticity,
            r_squared=r_squared,
            baseline_units=analysis.baseline_units,
            sample_size=analysis.sample_size,
            reliable=analysis.reliable,
        )
        return await self._finalize(output, request, context)
