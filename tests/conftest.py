"""Shared deterministic fixtures."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from revenue_manager.application.models import (
    CompetitorPriceObservation,
    DemandObservation,
    MarketSignal,
    OptimizationRequest,
    PricingConstraints,
    ProductSnapshot,
    ReviewObservation,
)


@pytest.fixture
def optimization_request() -> OptimizationRequest:
    """Return a well-conditioned request that needs no external service."""

    start = datetime(2026, 7, 1, tzinfo=UTC)
    prices_and_units = [
        ("18.00", 140.0),
        ("19.00", 128.0),
        ("20.00", 115.0),
        ("21.00", 105.0),
        ("22.00", 96.0),
        ("23.00", 88.0),
    ]
    return OptimizationRequest(
        tenant_id="tenant-demo",
        product=ProductSnapshot(
            product_id="sku-coffee-1kg",
            name="Premium whole-bean coffee",
            category="grocery/coffee",
            currency="USD",
            current_price=Decimal("20.00"),
            unit_cost=Decimal("10.00"),
        ),
        constraints=PricingConstraints(
            floor_price=Decimal("16.00"),
            ceiling_price=Decimal("25.00"),
            minimum_margin_rate=0.30,
            max_price_change_rate=0.20,
            price_increment=Decimal("0.05"),
            require_human_approval=True,
        ),
        demand_history=[
            DemandObservation(
                observed_at=start + timedelta(days=index),
                price=Decimal(price),
                units_sold=units,
            )
            for index, (price, units) in enumerate(prices_and_units)
        ],
        market_signals=[
            MarketSignal(name="seasonal demand", impact_score=0.30, confidence=0.8),
            MarketSignal(name="input cost stability", impact_score=0.05, confidence=0.7),
        ],
        competitor_prices=[
            CompetitorPriceObservation(competitor="Alpha", price=Decimal("19.50")),
            CompetitorPriceObservation(competitor="Bravo", price=Decimal("21.00")),
            CompetitorPriceObservation(
                competitor="Charlie", price=Decimal("22.00"), promotion="bundle"
            ),
        ],
        reviews=[
            ReviewObservation(rating=5, text="Excellent quality and great value"),
            ReviewObservation(rating=4, text="Fast delivery and reliable quality"),
            ReviewObservation(rating=2, text="Delivery was late and support was slow"),
        ],
    )
