"""Typed LangGraph orchestration for the revenue workflow."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol, cast
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict

from revenue_manager.agents import (
    CompetitorAnalysisAgent,
    DemandAnalysisAgent,
    ExecutiveSummaryAgent,
    MarketResearchAgent,
    PricingRecommendationAgent,
    ReviewAnalysisAgent,
)
from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentStatus,
    CompetitorAnalysisOutput,
    DemandAnalysisOutput,
    ExecutiveSummaryInput,
    ExecutiveSummaryOutput,
    GuardrailCheck,
    GuardrailStatus,
    MarketResearchOutput,
    OptimizationRequest,
    OptimizationResult,
    OptimizationStatus,
    PricingAction,
    PricingRecommendationInput,
    PricingRecommendationOutput,
    ReviewAnalysisOutput,
    utc_now,
)
from revenue_manager.application.ports import (
    AgentPort,
    MemoryPort,
    StructuredModelPort,
)
from revenue_manager.application.tooling import ToolRegistry


class WorkflowState(BaseModel):
    """Runtime-validated graph state with disjoint optional node outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    request: OptimizationRequest
    context: AgentExecutionContext
    started_at: datetime
    market_research: MarketResearchOutput | None = None
    competitor_analysis: CompetitorAnalysisOutput | None = None
    demand_analysis: DemandAnalysisOutput | None = None
    review_analysis: ReviewAnalysisOutput | None = None
    pricing_recommendation: PricingRecommendationOutput | None = None
    executive_summary: ExecutiveSummaryOutput | None = None


class _CompiledWorkflow(Protocol):
    async def ainvoke(self, state: WorkflowState) -> Mapping[str, object]: ...


def _required[StateValueT](value: StateValueT | None, name: str) -> StateValueT:
    if value is None:
        raise RuntimeError(f"Workflow state is missing required field: {name}")
    return value


class RevenueOptimizationWorkflow:
    """Coordinate parallel evidence gathering, pricing, and synthesis."""

    def __init__(
        self,
        *,
        market_agent: AgentPort[OptimizationRequest, MarketResearchOutput] | None = None,
        competitor_agent: AgentPort[OptimizationRequest, CompetitorAnalysisOutput] | None = None,
        demand_agent: AgentPort[OptimizationRequest, DemandAnalysisOutput] | None = None,
        review_agent: AgentPort[OptimizationRequest, ReviewAnalysisOutput] | None = None,
        pricing_agent: AgentPort[PricingRecommendationInput, PricingRecommendationOutput]
        | None = None,
        executive_agent: AgentPort[ExecutiveSummaryInput, ExecutiveSummaryOutput] | None = None,
        model: StructuredModelPort | None = None,
        memory: MemoryPort | None = None,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        market_tools = (
            tool_registry.for_agent(
                agent_name=MarketResearchAgent.name,
                allowed_tools=MarketResearchAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        competitor_tools = (
            tool_registry.for_agent(
                agent_name=CompetitorAnalysisAgent.name,
                allowed_tools=CompetitorAnalysisAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        demand_tools = (
            tool_registry.for_agent(
                agent_name=DemandAnalysisAgent.name,
                allowed_tools=DemandAnalysisAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        review_tools = (
            tool_registry.for_agent(
                agent_name=ReviewAnalysisAgent.name,
                allowed_tools=ReviewAnalysisAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        pricing_tools = (
            tool_registry.for_agent(
                agent_name=PricingRecommendationAgent.name,
                allowed_tools=PricingRecommendationAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        executive_tools = (
            tool_registry.for_agent(
                agent_name=ExecutiveSummaryAgent.name,
                allowed_tools=ExecutiveSummaryAgent.supported_tools,
            )
            if tool_registry is not None
            else None
        )
        self.market_agent = market_agent or MarketResearchAgent(
            model=model, memory=memory, tool_executor=market_tools
        )
        self.competitor_agent = competitor_agent or CompetitorAnalysisAgent(
            model=model, memory=memory, tool_executor=competitor_tools
        )
        self.demand_agent = demand_agent or DemandAnalysisAgent(
            model=model, memory=memory, tool_executor=demand_tools
        )
        self.review_agent = review_agent or ReviewAnalysisAgent(
            model=model, memory=memory, tool_executor=review_tools
        )
        self.pricing_agent = pricing_agent or PricingRecommendationAgent(
            model=model, memory=memory, tool_executor=pricing_tools
        )
        self.executive_agent = executive_agent or ExecutiveSummaryAgent(
            model=model, memory=memory, tool_executor=executive_tools
        )
        self._graph = self._build_graph()

    def _build_graph(self) -> _CompiledWorkflow:
        graph = StateGraph(WorkflowState)
        graph.add_node("market_research", self._market_node)
        graph.add_node("competitor_analysis", self._competitor_node)
        graph.add_node("demand_analysis", self._demand_node)
        graph.add_node("review_analysis", self._review_node)
        graph.add_node("pricing_recommendation", self._pricing_node)
        graph.add_node("executive_summary", self._executive_node)
        research_nodes = [
            "market_research",
            "competitor_analysis",
            "demand_analysis",
            "review_analysis",
        ]
        for node in research_nodes:
            graph.add_edge(START, node)
        graph.add_edge(research_nodes, "pricing_recommendation")
        graph.add_edge("pricing_recommendation", "executive_summary")
        graph.add_edge("executive_summary", END)
        return cast(_CompiledWorkflow, graph.compile())

    async def execute(self, request: OptimizationRequest, run_id: UUID | str) -> OptimizationResult:
        """Execute one isolated run and always return a typed result."""

        run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
        started_at = utc_now()
        context = AgentExecutionContext(run_id=run_uuid, request_id=request.request_id)
        initial = WorkflowState(request=request, context=context, started_at=started_at)
        try:
            final = WorkflowState.model_validate(await self._graph.ainvoke(initial))
            return self._result_from_state(final, run_uuid, started_at)
        except Exception as exc:
            return self._catastrophic_result(request, run_uuid, started_at, exc)

    async def _market_node(self, state: WorkflowState) -> dict[str, MarketResearchOutput]:
        try:
            output = await self.market_agent.run(state.request, state.context)
        except Exception as exc:
            output = MarketResearchOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Market research failed.",
                warnings=[f"{type(exc).__name__} at the market agent boundary."],
            )
        return {"market_research": output}

    async def _competitor_node(self, state: WorkflowState) -> dict[str, CompetitorAnalysisOutput]:
        try:
            output = await self.competitor_agent.run(state.request, state.context)
        except Exception as exc:
            output = CompetitorAnalysisOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Competitor analysis failed.",
                warnings=[f"{type(exc).__name__} at the competitor agent boundary."],
            )
        return {"competitor_analysis": output}

    async def _demand_node(self, state: WorkflowState) -> dict[str, DemandAnalysisOutput]:
        try:
            output = await self.demand_agent.run(state.request, state.context)
        except Exception as exc:
            output = DemandAnalysisOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Demand analysis failed.",
                warnings=[f"{type(exc).__name__} at the demand agent boundary."],
            )
        return {"demand_analysis": output}

    async def _review_node(self, state: WorkflowState) -> dict[str, ReviewAnalysisOutput]:
        try:
            output = await self.review_agent.run(state.request, state.context)
        except Exception as exc:
            output = ReviewAnalysisOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Review analysis failed.",
                warnings=[f"{type(exc).__name__} at the review agent boundary."],
            )
        return {"review_analysis": output}

    async def _pricing_node(self, state: WorkflowState) -> dict[str, PricingRecommendationOutput]:
        request = state.request
        payload = PricingRecommendationInput(
            request=request,
            market_research=_required(state.market_research, "market_research"),
            competitor_analysis=_required(state.competitor_analysis, "competitor_analysis"),
            demand_analysis=_required(state.demand_analysis, "demand_analysis"),
            review_analysis=_required(state.review_analysis, "review_analysis"),
        )
        try:
            output = await self.pricing_agent.run(payload, state.context)
        except Exception as exc:
            output = self._failed_pricing(request, exc)
        return {"pricing_recommendation": output}

    async def _executive_node(self, state: WorkflowState) -> dict[str, ExecutiveSummaryOutput]:
        payload = ExecutiveSummaryInput(
            request=state.request,
            market_research=_required(state.market_research, "market_research"),
            competitor_analysis=_required(state.competitor_analysis, "competitor_analysis"),
            demand_analysis=_required(state.demand_analysis, "demand_analysis"),
            review_analysis=_required(state.review_analysis, "review_analysis"),
            pricing_recommendation=_required(
                state.pricing_recommendation, "pricing_recommendation"
            ),
        )
        try:
            output = await self.executive_agent.run(payload, state.context)
        except Exception as exc:
            output = ExecutiveSummaryOutput(
                status=AgentStatus.FAILED,
                confidence=0,
                summary="Executive synthesis failed.",
                warnings=[f"{type(exc).__name__} at the executive agent boundary."],
                headline="Recommendation unavailable",
                recommendation="Keep the current price and inspect the failed run.",
                risks=["The executive synthesis did not complete."],
                next_actions=["Inspect the run trace before retrying."],
                guardrails_passed=False,
            )
        return {"executive_summary": output}

    def _result_from_state(
        self, state: WorkflowState, run_id: UUID, started_at: datetime
    ) -> OptimizationResult:
        outputs = [
            _required(state.market_research, "market_research"),
            _required(state.competitor_analysis, "competitor_analysis"),
            _required(state.demand_analysis, "demand_analysis"),
            _required(state.review_analysis, "review_analysis"),
            _required(state.pricing_recommendation, "pricing_recommendation"),
            _required(state.executive_summary, "executive_summary"),
        ]
        pricing = _required(state.pricing_recommendation, "pricing_recommendation")
        status = (
            OptimizationStatus.FAILED
            if pricing.status is AgentStatus.FAILED
            else OptimizationStatus.PARTIAL
            if any(output.status is not AgentStatus.SUCCESS for output in outputs)
            else OptimizationStatus.SUCCESS
        )
        warnings = list(dict.fromkeys(warning for output in outputs for warning in output.warnings))
        return OptimizationResult(
            run_id=run_id,
            request_id=state.request.request_id,
            status=status,
            started_at=started_at,
            completed_at=utc_now(),
            market_research=_required(state.market_research, "market_research"),
            competitor_analysis=_required(state.competitor_analysis, "competitor_analysis"),
            demand_analysis=_required(state.demand_analysis, "demand_analysis"),
            review_analysis=_required(state.review_analysis, "review_analysis"),
            pricing_recommendation=pricing,
            executive_summary=_required(state.executive_summary, "executive_summary"),
            warnings=warnings,
        )

    def _failed_pricing(
        self, request: OptimizationRequest, exc: Exception
    ) -> PricingRecommendationOutput:
        return PricingRecommendationOutput(
            status=AgentStatus.FAILED,
            confidence=0,
            summary="Pricing failed closed at the agent boundary.",
            warnings=[f"{type(exc).__name__} at the pricing agent boundary."],
            action=PricingAction.HOLD,
            current_price=request.product.current_price,
            recommended_price=request.product.current_price,
            guardrails_passed=False,
            guardrails=[
                GuardrailCheck(
                    name="pricing_execution",
                    status=GuardrailStatus.FAILED,
                    detail="Pricing execution did not complete.",
                )
            ],
        )

    def _catastrophic_result(
        self,
        request: OptimizationRequest,
        run_id: UUID,
        started_at: datetime,
        exc: Exception,
    ) -> OptimizationResult:
        warning = f"{type(exc).__name__} at the workflow boundary."
        market = MarketResearchOutput(
            status=AgentStatus.FAILED, confidence=0, summary="Workflow failed.", warnings=[warning]
        )
        competitor = CompetitorAnalysisOutput(
            status=AgentStatus.FAILED, confidence=0, summary="Workflow failed.", warnings=[warning]
        )
        demand = DemandAnalysisOutput(
            status=AgentStatus.FAILED, confidence=0, summary="Workflow failed.", warnings=[warning]
        )
        reviews = ReviewAnalysisOutput(
            status=AgentStatus.FAILED, confidence=0, summary="Workflow failed.", warnings=[warning]
        )
        pricing = self._failed_pricing(request, exc)
        executive = ExecutiveSummaryOutput(
            status=AgentStatus.FAILED,
            confidence=0,
            summary="Workflow failed safely.",
            warnings=[warning],
            headline="No price change",
            recommendation="Keep the current price and inspect the failed run.",
            risks=[warning],
            next_actions=["Inspect the run trace before retrying."],
            guardrails_passed=False,
        )
        return OptimizationResult(
            run_id=run_id,
            request_id=request.request_id,
            status=OptimizationStatus.FAILED,
            started_at=started_at,
            completed_at=utc_now(),
            market_research=market,
            competitor_analysis=competitor,
            demand_analysis=demand,
            review_analysis=reviews,
            pricing_recommendation=pricing,
            executive_summary=executive,
            warnings=[warning],
        )
