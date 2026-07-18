"""Public contract tests."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from revenue_manager.application.models import PricingConstraints, ProductSnapshot


def test_contracts_forbid_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        ProductSnapshot(  # type: ignore[call-arg]
            product_id="sku",
            name="Name",
            current_price=Decimal("10"),
            unit_cost=Decimal("5"),
            surprise=True,
        )


def test_pricing_constraints_reject_inverted_bounds() -> None:
    with pytest.raises(ValidationError, match="floor_price"):
        PricingConstraints(floor_price=Decimal("20"), ceiling_price=Decimal("10"))
