from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.purchases import PurchaseItemCreate


pytestmark = pytest.mark.unit


def test_repeated_purchase_lines_with_different_unit_costs_are_valid():
    first = PurchaseItemCreate(
        purchase_id=12,
        product_id=7,
        quantity=5,
        unit_cost=10.25,
    )
    second = PurchaseItemCreate(
        purchase_id=12,
        product_id=7,
        quantity=3,
        unit_cost=11.50,
    )

    assert first.product_id == second.product_id
    assert first.purchase_id == second.purchase_id
    assert first.quantity == 5
    assert second.quantity == 3
    assert Decimal(str(first.unit_cost)) == Decimal("10.25")
    assert Decimal(str(second.unit_cost)) == Decimal("11.5")


def test_purchase_item_rejects_non_positive_quantity_and_negative_cost():
    with pytest.raises(ValidationError):
        PurchaseItemCreate(
            purchase_id=12,
            product_id=7,
            quantity=0,
            unit_cost=10,
        )

    with pytest.raises(ValidationError):
        PurchaseItemCreate(
            purchase_id=12,
            product_id=7,
            quantity=2,
            unit_cost=-1,
        )
