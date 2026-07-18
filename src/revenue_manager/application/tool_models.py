"""Versioned contracts for deterministic, read-only agent tools."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from revenue_manager.application.models import (
    CompetitivePosition,
    CompetitorPriceObservation,
    ContractModel,
    DemandObservation,
    GuardrailCheck,
    MarketSignal,
    MarketTrend,
    PricingConstraints,
    PricingRecommendationOutput,
    ReviewObservation,
)


class MarketSignalAggregationInput(ContractModel):
    signals: list[MarketSignal] = Field(min_length=1, max_length=500)


class MarketSignalAggregationOutput(ContractModel):
    weighted_impact: float = Field(ge=-1, le=1)
    trend: MarketTrend
    demand_multiplier: float = Field(ge=0.5, le=1.5)
    confidence: float = Field(ge=0, le=1)
    signal_count: int = Field(ge=1)


class CompetitorPriceAggregationInput(ContractModel):
    current_price: Decimal = Field(gt=0)
    observations: list[CompetitorPriceObservation] = Field(min_length=1, max_length=2_000)


class CompetitorPriceAggregationOutput(ContractModel):
    median_price: Decimal = Field(gt=0)
    lowest_price: Decimal = Field(gt=0)
    highest_price: Decimal = Field(gt=0)
    price_index: float = Field(ge=0)
    position: CompetitivePosition
    active_promotions: int = Field(ge=0)
    observation_count: int = Field(ge=1)


class DemandElasticityInput(ContractModel):
    current_price: Decimal = Field(gt=0)
    observations: list[DemandObservation] = Field(max_length=10_000)


class DemandElasticityOutput(ContractModel):
    estimate_available: bool
    elasticity: float | None = None
    r_squared: float | None = Field(default=None, ge=0, le=1)
    baseline_units: float | None = Field(default=None, ge=0)
    sample_size: int = Field(ge=0)
    reliable: bool = False
    confidence: float = Field(ge=0, le=1)
    warnings: list[str] = Field(default_factory=list)


class ReviewSignalInput(ContractModel):
    reviews: list[ReviewObservation] = Field(min_length=1, max_length=5_000)


class ReviewSignalOutput(ContractModel):
    average_rating: float = Field(ge=1, le=5)
    sentiment_score: float = Field(ge=-1, le=1)
    review_count: int = Field(ge=1)
    positive_themes: list[str] = Field(default_factory=list)
    negative_themes: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)


class PricingGuardrailInput(ContractModel):
    current_price: Decimal = Field(gt=0)
    candidate_price: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(ge=0)
    constraints: PricingConstraints
    demand_reliable: bool


class PricingGuardrailOutput(ContractModel):
    guardrails_passed: bool
    checks: list[GuardrailCheck] = Field(min_length=1)


class ExecutiveResultValidationInput(ContractModel):
    pricing: PricingRecommendationOutput
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class ExecutiveResultValidationOutput(ContractModel):
    valid: bool
    issues: list[str] = Field(default_factory=list)
    headline: str
    recommendation: str


__all__ = [name for name in globals() if not name.startswith("_")]
