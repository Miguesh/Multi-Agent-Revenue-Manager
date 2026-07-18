"""Pure pricing guardrails and scenario helpers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from math import pow


class InvalidPricingPolicyError(ValueError):
    """Raised when configured guardrails produce no safe price range."""


@dataclass(frozen=True, slots=True)
class PriceBounds:
    """Effective inclusive price bounds after all guardrails."""

    lower: Decimal
    upper: Decimal


def _snap(value: Decimal, increment: Decimal, rounding: str = ROUND_HALF_UP) -> Decimal:
    if increment <= 0:
        raise InvalidPricingPolicyError("price increment must be positive")
    return (value / increment).to_integral_value(rounding=rounding) * increment


def effective_price_bounds(
    *,
    current_price: Decimal,
    unit_cost: Decimal,
    floor_price: Decimal | None,
    ceiling_price: Decimal | None,
    minimum_margin_rate: float,
    max_price_change_rate: float,
    increment: Decimal,
) -> PriceBounds:
    """Combine margin, absolute, and movement limits into one safe range."""

    if current_price <= 0 or unit_cost < 0:
        raise InvalidPricingPolicyError("current price must be positive and cost non-negative")
    if not 0 <= minimum_margin_rate < 1:
        raise InvalidPricingPolicyError("minimum margin rate must be in [0, 1)")
    if not 0 <= max_price_change_rate <= 1:
        raise InvalidPricingPolicyError("maximum price change rate must be in [0, 1]")

    margin_floor = unit_cost / Decimal(str(1 - minimum_margin_rate))
    movement_floor = current_price * Decimal(str(1 - max_price_change_rate))
    movement_ceiling = current_price * Decimal(str(1 + max_price_change_rate))
    lower = max(Decimal("0.01"), margin_floor, movement_floor, floor_price or Decimal("0"))
    upper = min(movement_ceiling, ceiling_price or movement_ceiling)
    lower = _snap(lower, increment, ROUND_CEILING)
    upper = _snap(upper, increment, ROUND_FLOOR)
    if lower > upper:
        raise InvalidPricingPolicyError("guardrails leave no feasible price")
    return PriceBounds(lower=lower, upper=upper)


def candidate_prices(
    bounds: PriceBounds,
    *,
    current_price: Decimal,
    increment: Decimal,
    anchors: Iterable[Decimal] = (),
    grid_points: int = 9,
) -> tuple[Decimal, ...]:
    """Build a small deterministic candidate set within safe bounds."""

    if grid_points < 2:
        raise ValueError("grid_points must be at least two")
    width = bounds.upper - bounds.lower
    step = width / Decimal(grid_points - 1) if width else Decimal("0")
    raw = [bounds.lower + step * index for index in range(grid_points)]
    raw.extend((bounds.lower, bounds.upper, current_price, *anchors))
    prices = {
        min(bounds.upper, max(bounds.lower, _snap(value, increment))) for value in raw if value > 0
    }
    return tuple(sorted(prices))


def forecast_units(
    *,
    baseline_units: float,
    baseline_price: Decimal,
    candidate_price: Decimal,
    elasticity: float,
    demand_multiplier: float = 1.0,
) -> float:
    """Forecast demand with a constant-elasticity curve."""

    if baseline_units < 0 or baseline_price <= 0 or candidate_price <= 0:
        raise ValueError("demand and prices must be non-negative and prices positive")
    forecast = baseline_units * pow(float(candidate_price / baseline_price), elasticity)
    return max(0.0, forecast * max(0.0, demand_multiplier))


def gross_margin_rate(price: Decimal, unit_cost: Decimal) -> float:
    """Return gross margin as a fraction of price."""

    if price <= 0:
        raise ValueError("price must be positive")
    return float((price - unit_cost) / price)
