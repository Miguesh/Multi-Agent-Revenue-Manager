"""Demand-model unit tests."""

from __future__ import annotations

import pytest

from revenue_manager.domain.demand import estimate_price_elasticity


def test_estimate_price_elasticity_recovers_inverse_curve() -> None:
    observations = [(10.0, 200.0), (12.0, 152.1), (15.0, 108.9), (20.0, 70.7)]

    estimate = estimate_price_elasticity(observations)

    assert estimate is not None
    assert estimate.elasticity == pytest.approx(-1.5, abs=0.03)
    assert estimate.r_squared > 0.99
    assert estimate.predict_units(10) == pytest.approx(200, rel=0.02)


@pytest.mark.parametrize(
    "observations",
    [
        [],
        [(10.0, 10.0), (12.0, 9.0)],
        [(10.0, 10.0), (10.0, 9.0), (10.0, 8.0)],
        [(10.0, 0.0), (11.0, -1.0), (12.0, 5.0)],
    ],
)
def test_estimate_price_elasticity_rejects_insufficient_data(
    observations: list[tuple[float, float]],
) -> None:
    assert estimate_price_elasticity(observations) is None


def test_predict_units_rejects_non_positive_price() -> None:
    estimate = estimate_price_elasticity([(10, 100), (12, 80), (15, 60)])

    assert estimate is not None
    with pytest.raises(ValueError, match="positive"):
        estimate.predict_units(0)
