"""Versioned, transport-safe application contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic import JsonValue as JsonValue

SCHEMA_VERSION: Literal["1.0"] = "1.0"


def utc_now() -> datetime:
    """Return an aware UTC timestamp."""

    return datetime.now(UTC)


class ContractModel(BaseModel):
    """Base for immutable, strict public contracts."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    schema_version: Literal["1.0"] = SCHEMA_VERSION


class AgentName(StrEnum):
    MARKET_RESEARCH = "market_research"
    COMPETITOR_ANALYSIS = "competitor_analysis"
    DEMAND_ANALYSIS = "demand_analysis"
    REVIEW_ANALYSIS = "review_analysis"
    PRICING_RECOMMENDATION = "pricing_recommendation"
    EXECUTIVE_SUMMARY = "executive_summary"


class AgentStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class OptimizationStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class EvidenceSourceType(StrEnum):
    USER_PROVIDED = "user_provided"
    INTERNAL_DATA = "internal_data"
    PUBLIC_WEB = "public_web"
    TOOL = "tool"
    MODEL = "model"


class MarketTrend(StrEnum):
    DECLINING = "declining"
    STABLE = "stable"
    GROWING = "growing"


class CompetitivePosition(StrEnum):
    BELOW_MARKET = "below_market"
    AT_MARKET = "at_market"
    ABOVE_MARKET = "above_market"
    UNKNOWN = "unknown"


class PricingAction(StrEnum):
    DECREASE = "decrease"
    HOLD = "hold"
    INCREASE = "increase"


class GuardrailStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NOT_EVALUATED = "not_evaluated"


class SourceReference(ContractModel):
    """Origin and freshness metadata for one input fact."""

    source_id: str = Field(min_length=1, max_length=255)
    source_name: str = Field(min_length=1, max_length=500)
    source_type: EvidenceSourceType = EvidenceSourceType.USER_PROVIDED
    uri: str | None = Field(default=None, max_length=2048)
    observed_at: datetime | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)
    tool_name: str | None = Field(default=None, max_length=255)


def user_provided_source() -> SourceReference:
    return SourceReference(source_id="request", source_name="optimization request")


class EvidenceItem(ContractModel):
    """A claim with traceable provenance."""

    evidence_id: str = Field(min_length=1, max_length=255)
    claim: str = Field(min_length=1, max_length=2000)
    value: JsonValue = None
    provenance: SourceReference


class ProductSnapshot(ContractModel):
    product_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=500)
    category: str | None = Field(default=None, max_length=255)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    current_price: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(ge=0)


class PricingConstraints(ContractModel):
    floor_price: Decimal | None = Field(default=None, gt=0)
    ceiling_price: Decimal | None = Field(default=None, gt=0)
    minimum_margin_rate: float = Field(default=0.10, ge=0, lt=1)
    max_price_change_rate: float = Field(default=0.15, ge=0, le=1)
    price_increment: Decimal = Field(default=Decimal("0.01"), gt=0)
    require_human_approval: Literal[True] = True

    @model_validator(mode="after")
    def validate_bounds(self) -> PricingConstraints:
        if (
            self.floor_price is not None
            and self.ceiling_price is not None
            and self.floor_price > self.ceiling_price
        ):
            raise ValueError("floor_price must not exceed ceiling_price")
        return self


class DemandObservation(ContractModel):
    observed_at: datetime
    price: Decimal = Field(gt=0)
    units_sold: float = Field(ge=0)
    stockout: bool = False
    provenance: SourceReference = Field(default_factory=user_provided_source)


class MarketSignal(ContractModel):
    name: str = Field(min_length=1, max_length=500)
    impact_score: float = Field(ge=-1, le=1)
    confidence: float = Field(default=0.5, ge=0, le=1)
    provenance: SourceReference = Field(default_factory=user_provided_source)


class CompetitorPriceObservation(ContractModel):
    competitor: str = Field(min_length=1, max_length=255)
    price: Decimal = Field(gt=0)
    promotion: str | None = Field(default=None, max_length=1000)
    observed_at: datetime | None = None
    provenance: SourceReference = Field(default_factory=user_provided_source)


class ReviewObservation(ContractModel):
    rating: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=10_000)
    observed_at: datetime | None = None
    provenance: SourceReference = Field(default_factory=user_provided_source)


class OptimizationRequest(ContractModel):
    """Complete immutable input snapshot for one optimization run."""

    request_id: UUID = Field(default_factory=uuid4)
    tenant_id: str = Field(min_length=1, max_length=255)
    product: ProductSnapshot
    constraints: PricingConstraints = Field(default_factory=PricingConstraints)
    demand_history: list[DemandObservation] = Field(default_factory=list, max_length=10_000)
    market_signals: list[MarketSignal] = Field(default_factory=list, max_length=500)
    competitor_prices: list[CompetitorPriceObservation] = Field(
        default_factory=list, max_length=2_000
    )
    reviews: list[ReviewObservation] = Field(default_factory=list, max_length=5_000)
    requested_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, JsonValue] = Field(default_factory=dict, max_length=100)


class AgentOutput(ContractModel):
    agent: AgentName
    status: AgentStatus
    confidence: float = Field(ge=0, le=1)
    summary: str
    warnings: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    model_enhanced: bool = False


class MarketResearchOutput(AgentOutput):
    agent: Literal[AgentName.MARKET_RESEARCH] = AgentName.MARKET_RESEARCH
    trend: MarketTrend = MarketTrend.STABLE
    weighted_impact: float = Field(default=0, ge=-1, le=1)
    demand_multiplier: float = Field(default=1, ge=0.5, le=1.5)
    signal_count: int = Field(default=0, ge=0)


class CompetitorAnalysisOutput(AgentOutput):
    agent: Literal[AgentName.COMPETITOR_ANALYSIS] = AgentName.COMPETITOR_ANALYSIS
    median_price: Decimal | None = None
    lowest_price: Decimal | None = None
    highest_price: Decimal | None = None
    price_index: float | None = Field(default=None, ge=0)
    position: CompetitivePosition = CompetitivePosition.UNKNOWN
    active_promotions: int = Field(default=0, ge=0)


class DemandAnalysisOutput(AgentOutput):
    agent: Literal[AgentName.DEMAND_ANALYSIS] = AgentName.DEMAND_ANALYSIS
    elasticity: float | None = None
    r_squared: float | None = Field(default=None, ge=0, le=1)
    baseline_units: float | None = Field(default=None, ge=0)
    sample_size: int = Field(default=0, ge=0)
    reliable: bool = False


class ReviewAnalysisOutput(AgentOutput):
    agent: Literal[AgentName.REVIEW_ANALYSIS] = AgentName.REVIEW_ANALYSIS
    average_rating: float | None = Field(default=None, ge=1, le=5)
    sentiment_score: float = Field(default=0, ge=-1, le=1)
    review_count: int = Field(default=0, ge=0)
    positive_themes: list[str] = Field(default_factory=list)
    negative_themes: list[str] = Field(default_factory=list)


class GuardrailCheck(ContractModel):
    name: str
    status: GuardrailStatus
    detail: str


class PricingCandidate(ContractModel):
    price: Decimal = Field(gt=0)
    forecast_units: float = Field(ge=0)
    expected_revenue: Decimal
    expected_contribution: Decimal
    margin_rate: float


class PricingRecommendationOutput(AgentOutput):
    agent: Literal[AgentName.PRICING_RECOMMENDATION] = AgentName.PRICING_RECOMMENDATION
    action: PricingAction = PricingAction.HOLD
    current_price: Decimal = Field(gt=0)
    recommended_price: Decimal = Field(gt=0)
    baseline_units: float | None = Field(default=None, ge=0)
    forecast_units: float | None = Field(default=None, ge=0)
    baseline_revenue: Decimal | None = None
    expected_revenue: Decimal | None = None
    baseline_contribution: Decimal | None = None
    expected_contribution: Decimal | None = None
    expected_revenue_change_rate: float | None = None
    expected_contribution_change_rate: float | None = None
    guardrails_passed: bool = False
    candidates: list[PricingCandidate] = Field(default_factory=list)
    guardrails: list[GuardrailCheck] = Field(default_factory=list)
    rationale: list[str] = Field(default_factory=list)


class ExecutiveSummaryOutput(AgentOutput):
    agent: Literal[AgentName.EXECUTIVE_SUMMARY] = AgentName.EXECUTIVE_SUMMARY
    headline: str
    recommendation: str
    key_findings: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    guardrails_passed: bool = False
    model_narrative: str | None = Field(default=None, max_length=2000)


class PricingRecommendationInput(ContractModel):
    request: OptimizationRequest
    market_research: MarketResearchOutput
    competitor_analysis: CompetitorAnalysisOutput
    demand_analysis: DemandAnalysisOutput
    review_analysis: ReviewAnalysisOutput


class ExecutiveSummaryInput(PricingRecommendationInput):
    pricing_recommendation: PricingRecommendationOutput


class OptimizationResult(ContractModel):
    advisory_only: Literal[True] = True
    human_approval_required: Literal[True] = True
    run_id: UUID
    request_id: UUID
    status: OptimizationStatus
    started_at: datetime
    completed_at: datetime
    market_research: MarketResearchOutput
    competitor_analysis: CompetitorAnalysisOutput
    demand_analysis: DemandAnalysisOutput
    review_analysis: ReviewAnalysisOutput
    pricing_recommendation: PricingRecommendationOutput
    executive_summary: ExecutiveSummaryOutput
    warnings: list[str] = Field(default_factory=list)


class RunRecord(ContractModel):
    """Durable lifecycle envelope used by API and persistence adapters."""

    run_id: UUID
    revision: int = Field(default=1, ge=1)
    status: RunStatus = RunStatus.PENDING
    request: OptimizationRequest
    result: OptimizationResult | None = None
    error: str | None = None
    idempotency_key: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    approved_at: datetime | None = None
    approved_by: str | None = Field(default=None, max_length=255)
    approval_note: str | None = Field(default=None, max_length=2000)
    canceled_at: datetime | None = None


class AgentExecutionContext(ContractModel):
    run_id: UUID
    request_id: UUID


class MemoryRecord(ContractModel):
    namespace: str
    key: str
    content: str
    created_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ExecutiveNarrative(ContractModel):
    """Optional bounded prose kept separate from deterministic decision fields."""

    narrative: str = Field(min_length=1, max_length=2000)


__all__ = [name for name in globals() if not name.startswith("_")]
