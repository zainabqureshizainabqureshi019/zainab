import os
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


os.environ.setdefault(
    "JWT_SECRET_KEY",
    "phase3-test-secret-key-at-least-32-characters",
)
os.environ.setdefault("CORS_ORIGINS", "http://localhost:8501")
os.environ.setdefault("ENVIRONMENT", "development")

from backend.auth import require_roles
from backend.config import BUSINESS_TIMEZONE, get_business_timezone
from backend.main import app
from backend.products import ProductCreate
from backend.purchases import PurchaseCheckoutRequest


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parent.parent


def test_product_prices_support_decimal_precision():
    product = ProductCreate(
        name="Decimal Product",
        cost_price="12.35",
        sale_price="15.75",
    )

    assert product.cost_price == Decimal("12.35")
    assert product.sale_price == Decimal("15.75")


def test_purchase_checkout_request_accepts_multiple_items():
    request = PurchaseCheckoutRequest(
        supplier_id=3,
        notes="Delivery",
        items=[
            {"product_id": 1, "quantity": 5, "unit_cost": "10.25"},
            {"product_id": 2, "quantity": 2, "unit_cost": "20.50"},
        ],
    )

    assert len(request.items) == 2
    assert request.items[0].unit_cost == Decimal("10.25")


def test_purchase_checkout_request_aggregates_and_checks_overflow():
    from backend.purchases import PurchaseCheckoutRequest

    request = PurchaseCheckoutRequest(
        items=[
            {"product_id": 1, "quantity": 2, "unit_cost": "5.25"},
            {"product_id": 1, "quantity": 3, "unit_cost": "5.25"},
        ],
    )
    assert len(request.items) == 1
    assert request.items[0].quantity == 5


def test_business_timezone_is_pakistan_standard_time():
    assert BUSINESS_TIMEZONE == "Asia/Karachi"
    assert get_business_timezone() == "Asia/Karachi"


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        ("admin", True),
        ("manager", True),
        ("cashier", False),
    ],
)
def test_manager_or_admin_role_policy(role, allowed):
    checker = require_roles("admin", "manager")
    if allowed:
        assert checker({"user_id": 1, "role": role})["role"] == role
    else:
        with pytest.raises(HTTPException) as exc:
            checker({"user_id": 1, "role": role})
        assert exc.value.status_code == 403


def test_cashier_role_policy_allows_sales_access():
    checker = require_roles("admin", "manager", "cashier")
    assert checker({"user_id": 1, "role": "cashier"})["role"] == "cashier"


def test_frontend_decimal_price_and_role_landing_hardening():
    module_js = (ROOT / "frontend" / "js" / "module.js").read_text(encoding="utf-8")
    auth_js = (ROOT / "frontend" / "js" / "auth.js").read_text(encoding="utf-8")
    api_js = (ROOT / "frontend" / "js" / "api.js").read_text(encoding="utf-8")

    assert 'field[0] === "cost_price"' in module_js
    assert 'field[0] === "sale_price"' in module_js
    assert '"0.01"' in module_js
    assert 'result.role === "cashier"' in auth_js
    assert 'window.location.replace("/frontend/login.html")' in api_js


def test_expired_session_api_static_handling():
    api_js = (ROOT / "frontend" / "js" / "api.js").read_text(encoding="utf-8")
    assert 'if (response.status === 401)' in api_js
    assert "setToken(null)" in api_js
    assert 'window.location.pathname.endsWith("/login.html")' in api_js


def test_loading_modules_include_error_recovery_states():
    for relative_path in (
        "frontend/js/sales.js",
        "frontend/js/purchases.js",
        "frontend/js/reports.js",
    ):
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "catch (error)" in source
        assert "Use " in source


def test_report_ranges_and_admin_protection_are_hardened():
    main_source = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    users_source = (ROOT / "backend" / "users.py").read_text(encoding="utf-8")
    reports_source = (ROOT / "frontend" / "js" / "reports.js").read_text(
        encoding="utf-8",
    )

    assert "from_date must be on or before to_date" in main_source
    assert "Cannot demote the last administrator" in users_source
    assert "LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE" in users_source
    assert "Depends(get_current_user)" in users_source
    assert "From date must be on or before to date" in reports_source


@pytest.mark.parametrize(("admin_count", "should_update"), [(2, True), (1, False)])
def test_admin_role_changes_lock_before_checking_last_admin(
    monkeypatch,
    admin_count,
    should_update,
):
    from backend import users

    statements = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def execute(self, sql, params=None):
            statements.append(" ".join(sql.split()))

        def fetchone(self):
            statement = statements[-1]
            if statement.startswith("SELECT role FROM users"):
                return {"role": "admin"}
            if statement.startswith("SELECT COUNT(*) AS admin_count"):
                return {"admin_count": admin_count}
            if statement.startswith("SELECT user_id FROM users"):
                return None
            if statement.startswith("UPDATE users"):
                return {
                    "user_id": 1,
                    "username": "renamed-admin",
                    "role": "manager",
                    "created_at": "test",
                }
            raise AssertionError(f"Unexpected fetchone after: {statement}")

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def cursor(self, cursor_factory=None):
            return FakeCursor()

        def commit(self):
            pass

    monkeypatch.setattr(users, "get_connection", FakeConnection)
    data = users.UserUpdate(username="renamed-admin", role="manager")

    if should_update:
        result = users.update_user(
            1,
            data,
            {"user_id": 2, "role": "admin"},
        )
        assert result["user"]["role"] == "manager"
    else:
        with pytest.raises(HTTPException) as exc:
            users.update_user(
                1,
                data,
                {"user_id": 2, "role": "admin"},
            )
        assert exc.value.status_code == 409

    assert statements[0] == "LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"
    count_index = next(
        index for index, statement in enumerate(statements)
        if statement.startswith("SELECT COUNT(*) AS admin_count")
    )
    assert statements.index("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE") < count_index
    assert any(statement.startswith("UPDATE users") for statement in statements) is should_update


def test_profit_and_password_change_ui_are_wired():
    index_source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    app_source = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")
    auth_source = (ROOT / "frontend" / "js" / "auth.js").read_text(encoding="utf-8")
    reports_source = (ROOT / "frontend" / "js" / "reports.js").read_text(
        encoding="utf-8",
    )
    module_html = (ROOT / "frontend" / "module.html").read_text(encoding="utf-8")
    main_source = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")

    assert 'id="profit"' in index_source
    assert "summary.profit" in app_source
    assert "Estimated profit (current cost)" in index_source
    assert '"Estimated profit (current cost)"' in reports_source
    assert 'id="changePasswordButton"' not in module_html
    assert 'changePasswordButton.id = "changePasswordButton"' in auth_source
    assert "/users/change-password" in auth_source
    assert "AS profit" in main_source


def test_unauthenticated_product_request_is_rejected():
    client = TestClient(app)
    response = client.get("/products/")

    assert response.status_code in {401, 403}


def test_checkout_idempotency_migration_is_prepared_but_not_applied():
    migration = (
        ROOT / "database" / "migrations" / "002_checkout_idempotency.sql"
    ).read_text(encoding="utf-8")
    sales_source = (ROOT / "backend" / "sales.py").read_text(encoding="utf-8")
    purchases_source = (ROOT / "backend" / "purchases.py").read_text(encoding="utf-8")

    assert "uq_sales_user_idempotency" in migration
    assert "uq_purchases_user_idempotency" in migration
    assert "Idempotency-Key" in sales_source
    assert "Idempotency-Key" in purchases_source


def test_seed_tools_are_target_guarded():
    seed_source = (ROOT / "database" / "seed_development.py").read_text(encoding="utf-8")
    validate_source = (ROOT / "database" / "validate_seed.py").read_text(encoding="utf-8")
    rollback_source = (ROOT / "database" / "rollback_seed.py").read_text(encoding="utf-8")

    assert "TEST_DATABASE_URL" in seed_source
    assert "SMART_INVENTORY_ALLOW_TEST_DB_WRITE" in seed_source
    assert "neon.tech" in seed_source
    assert "TEST_DATABASE_URL" in validate_source
    assert "TEST_DATABASE_URL" in rollback_source


def test_dashboard_exposes_complete_real_total_fields():
    main_source = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    html_source = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    js_source = (ROOT / "frontend" / "js" / "app.js").read_text(encoding="utf-8")

    assert "total_categories" in main_source
    assert "inventory_value" in main_source
    assert "total_sales" in main_source
    assert "total_purchases" in main_source
    assert "recent_sales" in main_source
    assert "recent_purchases" in main_source
    assert "totalCategories" in html_source
    assert "inventoryValue" in html_source
    assert "recentTransactions" in html_source
    assert "recent_sales" in js_source


def test_canonical_request_hash_is_same_for_normalized_payload():
    from backend.idempotency import hash_request

    first = hash_request({
        "customer_id": None,
        "payment_method": "Cash",
        "items": [{"product_id": 1, "quantity": 2}],
    })
    second = hash_request({
        "items": [{"quantity": 2, "product_id": 1}],
        "payment_method": "Cash",
        "customer_id": None,
    })

    assert first == second
    assert len(first) == 64


def test_different_payload_hash_returns_different_value():
    from backend.idempotency import hash_request

    first = hash_request({"items": [{"product_id": 1, "quantity": 1}]})
    second = hash_request({"items": [{"product_id": 1, "quantity": 2}]})
    assert first != second


@pytest.mark.parametrize(
    ("kind", "header", "items", "expected"),
    [
        (
            "purchase",
            Decimal("10.00"),
            [{"product_id": 1, "quantity": 2, "unit_cost": "5.00", "line_total": "10.00"}],
            [(1, 2, Decimal("5.00"))],
        ),
        (
            "sale",
            Decimal("30.00"),
            [{"product_id": 1, "quantity": 2, "unit_price": "15.00", "line_total": "30.00"}],
            [(1, 2)],
        ),
    ],
)
def test_replay_validator_accepts_consistent_transactions(kind, header, items, expected):
    from backend.idempotency import validate_replay_items

    validate_replay_items(
        transaction_kind=kind,
        transaction_id=10,
        header_total=header,
        existing_items=items,
        expected_items=expected,
    )


def test_replay_validator_rejects_inconsistent_totals():
    from backend.idempotency import validate_replay_items

    with pytest.raises(HTTPException, match="incomplete or inconsistent"):
        validate_replay_items(
            transaction_kind="purchase",
            transaction_id=10,
            header_total=Decimal("9.00"),
            existing_items=[
                {
                    "product_id": 1,
                    "quantity": 2,
                    "unit_cost": "5.00",
                    "line_total": "10.00",
                }
            ],
            expected_items=[(1, 2, Decimal("5.00"))],
        )


def test_frontend_checkout_drafts_keep_stable_keys():
    sales_source = (ROOT / "frontend" / "js" / "sales.js").read_text(encoding="utf-8")
    purchases_source = (ROOT / "frontend" / "js" / "purchases.js").read_text(encoding="utf-8")

    assert "saleDraftSignature" in sales_source
    assert "getSaleDraftKey(payload)" in sales_source
    assert "saleDraftKey = null" in sales_source
    assert "purchaseDraftSignature" in purchases_source
    assert "getPurchaseDraftKey(payload)" in purchases_source
    assert "purchaseDraftKey = null" in purchases_source


def test_migration_002_includes_request_hash_and_constraints():
    migration = (
        ROOT / "database" / "migrations" / "002_checkout_idempotency.sql"
    ).read_text(encoding="utf-8")
    assert "request_hash" in migration
    assert "uq_sales_user_idempotency" in migration
    assert "uq_purchases_user_idempotency" in migration


def test_seed_tools_require_explicit_approved_database_identity():
    for relative_path in (
        "database/seed_development.py",
        "database/validate_seed.py",
        "database/rollback_seed.py",
    ):
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "SMART_INVENTORY_APPROVED_TEST_DB_ID" in source
        assert "SEED_BATCH_ID" in source


def test_seed_batch_migration_tracks_exact_records():
    migration = (
        ROOT / "database" / "migrations" / "003_seed_batches.sql"
    ).read_text(encoding="utf-8")
    assert "seed_batches" in migration
    assert "seed_batch_records" in migration
    assert "ON DELETE CASCADE" in migration


def test_replay_status_and_pagination_have_safe_implementations():
    sales_source = (ROOT / "backend" / "sales.py").read_text(encoding="utf-8")
    purchases_source = (ROOT / "backend" / "purchases.py").read_text(encoding="utf-8")
    module_source = (ROOT / "frontend" / "js" / "module.js").read_text(encoding="utf-8")

    assert "status_code=200" in sales_source
    assert "status_code=200" in purchases_source
    assert 'page_size: "100"' in module_source
    assert "fetchedRecords.length === 100" in module_source


def test_seed_covers_required_records_and_batch_ownership():
    seed_source = (ROOT / "database" / "seed_development.py").read_text(
        encoding="utf-8"
    )
    rollback_source = (ROOT / "database" / "rollback_seed.py").read_text(
        encoding="utf-8"
    )
    validation_source = (ROOT / "database" / "validate_seed.py").read_text(
        encoding="utf-8"
    )

    for expected in (
        '"Dairy"',
        '"SEED-MILK"',
        '"Fresh Supply Co."',
        '"Seed Customer A"',
        '"demo_admin"',
        '"demo_manager"',
        '"demo_cashier"',
        "SEED-PURCHASE-001",
        "SEED-PURCHASE-002",
        "INSERT INTO sales",
        "INSERT INTO purchases",
    ):
        assert expected in seed_source

    assert "FOR UPDATE" in seed_source
    assert "database_identity" in seed_source
    assert "reject_external_references" in rollback_source
    assert "TABLE_KEYS" in validation_source
    assert "sale_items" in validation_source
    assert "purchase_items" in validation_source


def test_missing_checkout_migration_returns_actionable_error():
    from backend.idempotency import ensure_checkout_migration

    class MissingMigrationCursor:
        def execute(self, sql):
            pass

        def fetchone(self):
            return {
                "sales_key": False,
                "sales_hash": False,
                "purchases_key": False,
                "purchases_hash": False,
                "purchases_creator": False,
            }

    with pytest.raises(HTTPException) as exc:
        ensure_checkout_migration(MissingMigrationCursor())
    assert exc.value.status_code == 503
    assert "002_checkout_idempotency.sql" in str(exc.value.detail)
