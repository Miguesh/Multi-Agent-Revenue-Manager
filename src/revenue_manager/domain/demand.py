"""Deterministic demand-estimation rules."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import exp, isfinite, log


@dataclass(frozen=True, slots=True)
class ElasticityEstimate:
    """Log-log ordinary-least-squares demand estimate."""

    elasticity: float
    intercept: float
    r_squared: float
    sample_size: int

    def predict_units(self, price: float) -> float:
        """Predict positive unit demand at ``price``."""

        if price <= 0:
            raise ValueError("price must be positive")
        prediction = exp(self.intercept + self.elasticity * log(price))
        return prediction if isfinite(prediction) else 0.0


def estimate_price_elasticity(
    observations: Iterable[tuple[float, float]],
) -> ElasticityEstimate | None:
    """Estimate elasticity from positive ``(price, units)`` observations.

    ``None`` is returned when there is not enough price variation for a
    meaningful estimate. This makes uncertainty explicit instead of inventing a
    default elasticity.
    """

    valid = [(price, units) for price, units in observations if price > 0 and units > 0]
    if len(valid) < 3 or len({price for price, _ in valid}) < 2:
        return None

    x_values = [log(price) for price, _ in valid]
    y_values = [log(units) for _, units in valid]
    x_mean = sum(x_values) / len(x_values)
    y_mean = sum(y_values) / len(y_values)
    x_variance = sum((value - x_mean) ** 2 for value in x_values)
    if x_variance <= 1e-12:
        return None

    covariance = sum(
        (x_value - x_mean) * (y_value - y_mean)
        for x_value, y_value in zip(x_values, y_values, strict=True)
    )
    elasticity = covariance / x_variance
    intercept = y_mean - elasticity * x_mean
    fitted = [intercept + elasticity * value for value in x_values]
    residual_sum = sum(
        (actual - prediction) ** 2 for actual, prediction in zip(y_values, fitted, strict=True)
    )
    total_sum = sum((actual - y_mean) ** 2 for actual in y_values)
    r_squared = 0.0 if total_sum <= 1e-12 else max(0.0, 1.0 - residual_sum / total_sum)

    return ElasticityEstimate(
        elasticity=elasticity,
        intercept=intercept,
        r_squared=min(1.0, r_squared),
        sample_size=len(valid),
    )
