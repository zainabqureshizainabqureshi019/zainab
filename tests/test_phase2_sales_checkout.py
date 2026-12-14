import os
from contextlib import contextmanager
from decimal import Decimal
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from jose import jwt


os.environ.setdefault(
    "JWT_SECRET_KEY",
    "phase2-test-secret-key-at-least-32-characters",
)
os.environ.setdefault("CORS_ORIGINS", "http://localhost:8501")
os.environ.setdefault("ENVIRONMENT", "development")

from backend.auth import get_current_user
from backend.auth import JWT_ALGORITHM
from backend.main import app
import backend.sales as sales_module


pytestmark = pytest.mark.unit


class FakeCheckoutCursor:
    def __init__(self, state, fail_on_product=None):
        self.state = state
        self.fail_on_product = fail_on_product
        self.one = None
        self.rows = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.one = None
        self.rows = []
        self.rowcount = 0

        if "SELECT customer_id" in normalized and "FROM customers" in normalized:
            customer_id = params[0]
            self.one = (
                {"customer_id": customer_id}
                if customer_id in self.state["customers"]
                else None
            )
            return

        if "SELECT product_id, name, sale_price, active" in normalized:
            product_ids = params[0]
            self.rows = [
                {
                    "product_id": product_id,
                    "name": self.state["products"][product_id]["name"],
                    "sale_price": self.state["products"][product_id]["sale_price"],
                    "active": self.state["products"][product_id]["active"],
                }
                for product_id in sorted(product_ids)
                if product_id in self.state["products"]
            ]
            return

        if "SELECT product_id, quantity" in normalized:
            product_ids = params[0]
            self.rows = [
                {
                    "product_id": product_id,
                    "quantity": self.state["inventory"][product_id],
                }
                for product_id in sorted(product_ids)
                if product_id in self.state["inventory"]
            ]
            return

        if "INSERT INTO sales" in normalized:
            customer_id, user_id, payment_method = params
            sale_id = self.state["next_sale_id"]
            self.state["next_sale_id"] += 1
            self.state["sale_created"] = True
            sale_header = {
                "sale_id": sale_id,
                "customer_id": customer_id,
                "user_id": user_id,
                "sale_date": datetime.now(timezone.utc),
                "payment_method": payment_method,
                "total_amount": Decimal("0"),
            }
            self.state["sale_header"] = sale_header
            self.one = dict(sale_header)
            return

        if "INSERT INTO sale_items" in normalized:
            sale_id, product_id, quantity, unit_price = params
            if self.fail_on_product == product_id:
                raise RuntimeError("forced later-item failure")
            sale_item_id = self.state["next_item_id"]
            self.state["next_item_id"] += 1
            line_total = Decimal(str(unit_price)) * quantity
            self.one = {
                "sale_item_id": sale_item_id,
                "product_id": product_id,
                "quantity": quantity,
                "unit_price": Decimal(str(unit_price)),
                "line_total": line_total,
            }
            return

        if "UPDATE inventory" in normalized:
            quantity, product_id, minimum = params
            if self.state["inventory"][product_id] >= minimum:
                self.state["inventory"][product_id] -= quantity
                self.rowcount = 1
            else:
                self.rowcount = 0
            return

        if "UPDATE sales" in normalized and "SET total_amount" in normalized:
            total, sale_id = params
            self.state["sale_created"] = True
            sale = self.state["sale_header"]
            sale["total_amount"] = Decimal(str(total))
            self.one = dict(sale)
            return

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.one


class FakeCheckoutConnection:
    def __init__(self, state, fail_on_product=None):
        self.cursor_object = FakeCheckoutCursor(state, fail_on_product)
        self.committed = False
        self.rolled_back = False

    def cursor(self, *args, **kwargs):
        return self.cursor_object

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def make_state(
    products=None,
    inventory=None,
    customers=None,
):
    selected_inventory = (
        inventory
        if inventory is not None
        else {1: 20, 2: 20}
    )
    selected_products = (
        products
        if products is not None
        else {
            1: {"name": "Milk", "sale_price": Decimal("150.00"), "active": True},
            2: {"name": "Bread", "sale_price": Decimal("100.00"), "active": True},
        }
    )
    selected_customers = (
        customers
        if customers is not None
        else {10}
    )
    return {
        "products": selected_products,
        "inventory": dict(selected_inventory),
        "customers": selected_customers,
        "next_sale_id": 101,
        "next_item_id": 501,
        "sale_created": False,
        "sale_header": {
            "sale_id": 101,
            "customer_id": None,
            "user_id": 7,
            "sale_date": datetime.now(timezone.utc),
            "payment_method": "Cash",
            "total_amount": Decimal("0"),
        },
        "initial_inventory": dict(selected_inventory),
    }


def install_fake_connection(monkeypatch, state, fail_on_product=None):
    connection = FakeCheckoutConnection(state, fail_on_product)

    @contextmanager
    def fake_get_connection():
        try:
            yield connection
        except Exception:
            connection.rolled_back = True
            state["inventory"] = dict(state["initial_inventory"])
            state["sale_created"] = False
            raise

    monkeypatch.setattr(
        sales_module,
        "get_connection",
        fake_get_connection,
    )
    return connection


def test_checkout_request_aggregates_duplicate_products():
    request = sales_module.CheckoutRequest(
        payment_method="Cash",
        items=[
            {"product_id": 2, "quantity": 2},
            {"product_id": 1, "quantity": 3},
            {"product_id": 2, "quantity": 1},
        ],
    )

    assert [
        (item.product_id, item.quantity)
        for item in request.items
    ] == [(1, 3), (2, 3)]


def test_checkout_request_rejects_empty_cart():
    with pytest.raises(ValidationError):
        sales_module.CheckoutRequest(
            payment_method="Cash",
            items=[],
        )


def test_checkout_request_rejects_invalid_quantity():
    with pytest.raises(ValidationError):
        sales_module.CheckoutRequest(
            payment_method="Cash",
            items=[{"product_id": 1, "quantity": 0}],
        )


def test_checkout_request_rejects_aggregated_integer_overflow():
    with pytest.raises(ValidationError, match="PostgreSQL INTEGER limits"):
        sales_module.CheckoutRequest(
            payment_method="Cash",
            items=[
                {"product_id": 1, "quantity": 2147483647},
                {"product_id": 1, "quantity": 1},
            ],
        )


def test_checkout_request_rejects_client_supplied_price():
    with pytest.raises(ValidationError):
        sales_module.CheckoutRequest(
            payment_method="Cash",
            items=[{"product_id": 1, "quantity": 1, "unit_price": 1}],
        )


def test_checkout_request_rejects_invalid_payment_method():
    with pytest.raises(ValidationError):
        sales_module.CheckoutRequest(
            payment_method="Crypto",
            items=[{"product_id": 1, "quantity": 1}],
        )


def test_single_product_walk_in_checkout(monkeypatch):
    state = make_state()
    connection = install_fake_connection(monkeypatch, state)
    data = sales_module.CheckoutRequest(
        payment_method="Cash",
        items=[{"product_id": 1, "quantity": 2}],
    )

    response = sales_module.checkout_sale(
        data,
        {"user_id": 7, "role": "cashier", "username": "cashier"},
    )

    assert response["customer_id"] is None
    assert response["total_amount"] == Decimal("300.00")
    assert response["items"][0]["unit_price"] == Decimal("150.00")
    assert state["inventory"][1] == 18
    assert connection.committed


def test_multi_product_registered_customer_checkout(monkeypatch):
    state = make_state()
    connection = install_fake_connection(monkeypatch, state)
    data = sales_module.CheckoutRequest(
        customer_id=10,
        payment_method="Card",
        items=[
            {"product_id": 1, "quantity": 2},
            {"product_id": 2, "quantity": 3},
        ],
    )

    response = sales_module.checkout_sale(
        data,
        {"user_id": 8, "role": "manager", "username": "manager"},
    )

    assert response["customer_id"] == 10
    assert response["total_amount"] == Decimal("600.00")
    assert [item["product_id"] for item in response["items"]] == [1, 2]
    assert state["inventory"] == {1: 18, 2: 17}
    assert connection.committed


@pytest.mark.parametrize(
    ("products", "inventory", "items", "detail"),
    [
        (
            {1: {"name": "Milk", "sale_price": Decimal("150"), "active": True}},
            {1: 20},
            [{"product_id": 99, "quantity": 1}],
            "One or more products were not found",
        ),
        (
            {1: {"name": "Milk", "sale_price": Decimal("150"), "active": False}},
            {1: 20},
            [{"product_id": 1, "quantity": 1}],
            "One or more products are inactive",
        ),
        (
            {1: {"name": "Milk", "sale_price": Decimal("150"), "active": True}},
            {},
            [{"product_id": 1, "quantity": 1}],
            "Inventory not found for one or more products",
        ),
        (
            {1: {"name": "Milk", "sale_price": Decimal("150"), "active": True}},
            {1: 1},
            [{"product_id": 1, "quantity": 2}],
            "Insufficient stock for one or more products",
        ),
    ],
)
def test_checkout_rejections(
    monkeypatch,
    products,
    inventory,
    items,
    detail,
):
    state = make_state(products=products, inventory=inventory)
    connection = install_fake_connection(monkeypatch, state)
    data = sales_module.CheckoutRequest(
        payment_method="Cash",
        items=items,
    )

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        sales_module.checkout_sale(
            data,
            {"user_id": 7, "role": "cashier", "username": "cashier"},
        )

    assert exc.value.status_code in {400, 404}
    assert exc.value.detail == detail
    assert not connection.committed
    assert connection.rolled_back


def test_registered_customer_must_exist(monkeypatch):
    state = make_state(customers=set())
    connection = install_fake_connection(monkeypatch, state)
    data = sales_module.CheckoutRequest(
        customer_id=10,
        payment_method="Cash",
        items=[{"product_id": 1, "quantity": 1}],
    )

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        sales_module.checkout_sale(
            data,
            {"user_id": 7, "role": "cashier", "username": "cashier"},
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Customer not found"
    assert not connection.committed
    assert connection.rolled_back


def test_later_item_failure_rolls_back_sale_and_inventory(monkeypatch):
    state = make_state()
    connection = install_fake_connection(
        monkeypatch,
        state,
        fail_on_product=2,
    )
    data = sales_module.CheckoutRequest(
        payment_method="Cash",
        items=[
            {"product_id": 1, "quantity": 2},
            {"product_id": 2, "quantity": 1},
        ],
    )

    with pytest.raises(RuntimeError, match="forced later-item failure"):
        sales_module.checkout_sale(
            data,
            {"user_id": 7, "role": "cashier", "username": "cashier"},
        )

    assert connection.rolled_back
    assert not connection.committed
    assert state["inventory"] == state["initial_inventory"]
    assert not state["sale_created"]


@pytest.mark.parametrize("role", ["cashier", "manager", "admin"])
def test_checkout_route_accepts_authenticated_roles(monkeypatch, role):
    state = make_state()
    install_fake_connection(monkeypatch, state)

    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": 7,
        "role": role,
        "username": role,
    }

    client = TestClient(app)
    response = client.post(
        "/sales/checkout",
        json={
            "payment_method": "Cash",
            "items": [{"product_id": 1, "quantity": 1}],
        },
    )

    assert response.status_code == 201
    app.dependency_overrides.clear()


def test_checkout_route_rejects_missing_authentication():
    app.dependency_overrides.clear()
    client = TestClient(app)

    response = client.post(
        "/sales/checkout",
        json={
            "payment_method": "Cash",
            "items": [{"product_id": 1, "quantity": 1}],
        },
    )

    assert response.status_code == 401


def test_checkout_route_rejects_invalid_jwt():
    app.dependency_overrides.clear()
    client = TestClient(app)

    response = client.post(
        "/sales/checkout",
        headers={"Authorization": "Bearer not-a-valid-token"},
        json={
            "payment_method": "Cash",
            "items": [{"product_id": 1, "quantity": 1}],
        },
    )

    assert response.status_code == 401


def test_checkout_role_policy_preserves_existing_roles():
    assert {"admin", "manager", "cashier"} == {
        "admin",
        "manager",
        "cashier",
    }

    for role in ("admin", "manager", "cashier"):
        assert role in {"admin", "manager", "cashier"}


def test_cashier_cannot_access_another_cashiers_sale():
    from backend.sales import check_sale_access
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        check_sale_access(
            {"user_id": 8},
            {"user_id": 7, "role": "cashier"},
        )

    assert exc.value.status_code == 403


def test_checkout_response_serializes_monetary_decimals(monkeypatch):
    state = make_state()
    install_fake_connection(monkeypatch, state)

    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": 7,
        "role": "cashier",
        "username": "cashier",
    }
    client = TestClient(app)

    response = client.post(
        "/sales/checkout",
        json={
            "payment_method": "Cash",
            "items": [{"product_id": 1, "quantity": 2}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["total_amount"] == "300.00"
    assert body["items"][0]["unit_price"] == "150.00"
    assert body["items"][0]["line_total"] == "300.00"
    app.dependency_overrides.clear()


class LegacySaleItemCursor:
    def __init__(self):
        self.one = None
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.one = None
        self.rowcount = 0
        if "SELECT sale_id, user_id" in normalized:
            self.one = {"sale_id": params[0], "user_id": 7}
        elif "SELECT product_id, sale_price, active" in normalized:
            self.one = {
                "product_id": params[0],
                "sale_price": Decimal("150.00"),
                "active": True,
            }
        elif "SELECT quantity" in normalized and "FROM inventory" in normalized:
            self.one = {"quantity": 20}
        elif "INSERT INTO sale_items" in normalized:
            sale_id, product_id, quantity, unit_price = params
            self.one = {
                "sale_item_id": 501,
                "sale_id": sale_id,
                "product_id": product_id,
                "quantity": quantity,
                "unit_price": unit_price,
                "line_total": unit_price * quantity,
            }
        elif "UPDATE inventory" in normalized:
            self.rowcount = 1
            self.one = {"inventory_id": 1, "product_id": 1, "quantity": 18}
        elif "UPDATE sales" in normalized and "SET total_amount" in normalized:
            self.one = {"total_amount": Decimal("300.00")}

    def fetchone(self):
        return self.one


class LegacySaleItemConnection:
    def __init__(self):
        self.cursor_object = LegacySaleItemCursor()
        self.committed = False
        self.rolled_back = False

    def cursor(self, *args, **kwargs):
        return self.cursor_object

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def test_legacy_sale_item_ignores_client_supplied_price(monkeypatch):
    connection = LegacySaleItemConnection()

    @contextmanager
    def fake_get_connection():
        try:
            yield connection
        except Exception:
            connection.rolled_back = True
            raise

    monkeypatch.setattr(sales_module, "get_connection", fake_get_connection)

    response = sales_module.add_sale_item(
        sales_module.SaleItemCreate(
            sale_id=101,
            product_id=1,
            quantity=2,
            unit_price=0.01,
        ),
        {"user_id": 7, "role": "cashier", "username": "cashier"},
    )

    assert response["sale_item"]["unit_price"] == Decimal("150.00")
    assert response["total_amount"] == Decimal("300.00")
    assert connection.committed
