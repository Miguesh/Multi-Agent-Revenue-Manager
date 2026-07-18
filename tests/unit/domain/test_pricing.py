"""Pricing-policy unit tests."""

from __future__ import annotations

from decimal import Decimal

import pytest

from revenue_manager.domain.pricing import (
    InvalidPricingPolicyError,
    PriceBounds,
    candidate_prices,
    effective_price_bounds,
    forecast_units,
    gross_margin_rate,
)


def test_effective_bounds_combine_margin_movement_and_absolute_limits() -> None:
    bounds = effective_price_bounds(
        current_price=Decimal("20"),
        unit_cost=Decimal("12"),
        floor_price=Decimal("15"),
        ceiling_price=Decimal("24"),
        minimum_margin_rate=0.40,
        max_price_change_rate=0.10,
        increment=Decimal("0.05"),
    )

    assert bounds.lower == Decimal("20")
    assert bounds.upper == Decimal("22")


def test_effective_bounds_fail_when_guardrails_conflict() -> None:
    with pytest.raises(InvalidPricingPolicyError, match="no feasible"):
        effective_price_bounds(
            current_price=Decimal("10"),
            unit_cost=Decimal("9"),
            floor_price=None,
            ceiling_price=Decimal("10"),
            minimum_margin_rate=0.50,
            max_price_change_rate=0.05,
            increment=Decimal("0.01"),
        )


def test_candidate_prices_are_unique_sorted_and_bounded() -> None:
    prices = candidate_prices(
        PriceBounds(Decimal("10"), Decimal("12")),
        current_price=Decimal("11"),
        increment=Decimal("0.10"),
        anchors=[Decimal("11.37"), Decimal("99")],
        grid_points=5,
    )

    assert prices == tuple(sorted(set(prices)))
    assert all(Decimal("10") <= price <= Decimal("12") for price in prices)
    assert Decimal("11.40") in prices


def test_forecast_and_margin_are_deterministic() -> None:
    units = forecast_units(
        baseline_units=100,
        baseline_price=Decimal("10"),
        candidate_price=Decimal("11"),
        elasticity=-1.5,
        demand_multiplier=1.1,
    )

    assert units == pytest.approx(95.37, rel=0.01)
    assert gross_margin_rate(Decimal("20"), Decimal("12")) == pytest.approx(0.4)
