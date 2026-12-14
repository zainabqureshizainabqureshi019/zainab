from decimal import Decimal
from datetime import datetime, timedelta, timezone
import sys

import pytest

from database.database_safety import validate_local_test_url
from database import seed_development
from database import rollback_seed
from database import validate_seed


pytestmark = pytest.mark.unit

PURCHASE_BATCH_CREATED_AT = datetime(2025, 1, 10, 12, 0, tzinfo=timezone.utc)
PURCHASE_EXPECTED_DATE = datetime(2025, 1, 6, 12, 0, tzinfo=timezone.utc)


class SeedInventoryCursor:
    def __init__(self, quantities, transaction_exists=False):
        self.quantities = quantities
        self.transaction_exists = transaction_exists
        self.rows = []
        self.purchase_items = []
        self.sale_items = []
        self.next_item_id = 1

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.rows = []
        if normalized.startswith("SELECT"):
            if self.transaction_exists:
                self.rows = [{"transaction_id": 1}]
            return

        if "INSERT INTO purchase_items" in normalized:
            self.purchase_items.append(params)
            self.rows = [{"purchase_item_id": self.next_item_id}]
            self.next_item_id += 1
            return

        if "INSERT INTO sale_items" in normalized:
            self.sale_items.append(params)
            self.rows = [{"sale_item_id": self.next_item_id}]
            self.next_item_id += 1
            return

        if "UPDATE inventory" in normalized:
            quantity_delta, product_id, _ = params
            current = self.quantities.get(product_id)
            if current is not None and current + quantity_delta >= 0:
                self.quantities[product_id] = current + quantity_delta
                self.rows = [{"inventory_id": product_id}]
            return

        raise AssertionError(f"Unexpected seed SQL: {normalized}")

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class SeedCategoryCursor:
    def __init__(self, categories):
        self.categories = list(categories)
        self.inserted_names = []
        self.rows = []
        self.next_id = max(
            (row["category_id"] for row in self.categories),
            default=0,
        ) + 1

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.rows = []
        if normalized == "SELECT category_id, name FROM categories":
            self.rows = list(self.categories)
            return
        if normalized.startswith("INSERT INTO categories"):
            name = params[0]
            self.inserted_names.append(name)
            self.rows = [{"category_id": self.next_id}]
            self.next_id += 1
            return
        raise AssertionError(f"Unexpected category SQL: {normalized}")

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class ReadOnlyConnectionStub:
    def __init__(self):
        self.session_options = None
        self.closed = False

    def set_session(self, **kwargs):
        self.session_options = kwargs

    def close(self):
        self.closed = True


class ExternalReferenceCursor:
    def __init__(self, reference_count):
        self.reference_count = reference_count
        self.statements = []

    def execute(self, sql, params):
        self.statements.append(sql)

    def fetchone(self):
        return (self.reference_count,)


class ValidationIdentityCursor:
    def __init__(self, identity):
        self.identity = identity
        self.statements = []

    def execute(self, sql):
        self.statements.append(sql)

    def fetchone(self):
        return self.identity


class SeedIdentityCursor:
    def __init__(self, identity):
        self.identity = identity
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(" ".join(sql.split()))

    def fetchone(self):
        return self.identity

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class SeedConnectionStub:
    def __init__(self, cursor):
        self.cursor_stub = cursor
        self.closed = False

    def cursor(self, **kwargs):
        return self.cursor_stub

    def close(self):
        self.closed = True


class PurchaseOwnershipCursor:
    def __init__(
        self,
        existing_purchase,
        item_rows,
        parent_owned=True,
        items_owned=True,
    ):
        if isinstance(existing_purchase, list):
            self.existing_purchases = existing_purchase
        else:
            self.existing_purchases = [existing_purchase]
        self.item_rows = item_rows
        self.parent_owned = parent_owned
        self.items_owned = items_owned
        self.rows = []
        self.statements = []
        self.calls = []

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.statements.append(normalized)
        self.calls.append((normalized, params))
        if "FROM public.purchases" in normalized:
            assert "WHERE notes=%s OR idempotency_key=%s" in normalized
            assert len(params) == 2
            sample_note, purchase_key = params
            self.rows = [
                purchase
                for purchase in self.existing_purchases
                if purchase["notes"] == sample_note
                or purchase["idempotency_key"] == purchase_key
            ]
        elif normalized.startswith("SELECT 1 FROM public.seed_batch_records"):
            self.rows = [(1,)] if self.parent_owned else []
        elif "SELECT purchase_item_id FROM public.purchase_items" in normalized:
            self.rows = [(row[0],) for row in self.item_rows]
        elif (
            "FROM public.seed_batch_records" in normalized
            and "record_id=ANY(%s)" in normalized
        ):
            self.rows = (
                [(row[0],) for row in self.item_rows]
                if self.items_owned
                else []
            )
        elif "SELECT product_id, quantity, unit_cost, line_total" in normalized:
            self.rows = [row[1:] for row in self.item_rows]
        else:
            raise AssertionError(f"Unexpected purchase SQL: {normalized}")

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows = self.rows
        self.rows = []
        return rows


class SaleOwnershipCursor:
    def __init__(
        self,
        existing_sale,
        item_rows,
        parent_owned=True,
        items_owned=True,
    ):
        self.existing_sales = (
            existing_sale if isinstance(existing_sale, list) else [existing_sale]
        )
        self.item_rows = item_rows
        self.parent_owned = parent_owned
        self.items_owned = items_owned
        self.rows = []
        self.statements = []
        self.calls = []

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.statements.append(normalized)
        self.calls.append((normalized, params))
        if "FROM public.sales" in normalized:
            assert "WHERE idempotency_key=%s" in normalized
            assert "user_id=%s" not in normalized
            assert len(params) == 1
            (sale_key,) = params
            self.rows = [
                sale
                for sale in self.existing_sales
                if sale["idempotency_key"] == sale_key
            ]
        elif normalized.startswith("SELECT 1 FROM public.seed_batch_records"):
            self.rows = [(1,)] if self.parent_owned else []
        elif "SELECT sale_item_id FROM public.sale_items" in normalized:
            self.rows = [(row[0],) for row in self.item_rows]
        elif (
            "FROM public.seed_batch_records" in normalized
            and "record_id=ANY(%s)" in normalized
        ):
            self.rows = (
                [(row[0],) for row in self.item_rows]
                if self.items_owned
                else []
            )
        elif "SELECT product_id, quantity, unit_price, line_total" in normalized:
            self.rows = [row[1:] for row in self.item_rows]
        else:
            raise AssertionError(f"Unexpected sale SQL: {normalized}")

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows = self.rows
        self.rows = []
        return rows


class TupleTransactionCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        assert "FROM public.purchase_items" in sql
        assert params == (19,)

    def fetchall(self):
        return self.rows


class StockOwnershipCursor:
    def __init__(self, product_ids):
        self.product_ids = product_ids
        self.statement = None

    def execute(self, sql, params):
        self.statement = sql
        assert params == ([100], [200])

    def fetchall(self):
        return [(product_id,) for product_id in self.product_ids]


class InventoryOwnershipCursor:
    def __init__(self, quantity):
        self.quantity = quantity
        self.statements = []

    def execute(self, sql, params):
        normalized = " ".join(sql.split())
        self.statements.append(normalized)
        if "FROM public.inventory i" in normalized:
            assert params == ([80],)
        elif "FROM public.purchase_items" in normalized:
            assert params == ([100],)
        elif "FROM public.sale_items" in normalized:
            assert params == ([200],)
        else:
            raise AssertionError(f"Unexpected ownership SQL: {normalized}")

    def fetchall(self):
        statement = self.statements[-1]
        if "FROM public.inventory i" in statement:
            return [(80, 55, self.quantity, "batch-time", "SEED-MILK", 12)]
        if "FROM public.purchase_items" in statement:
            return [(55, 5)]
        return [(55, 2)]


class UserHashCursor:
    def __init__(self, rows):
        self.rows = rows
        self.statements = []

    def execute(self, sql, params):
        self.statements.append(sql)
        assert params == ([9],)

    def fetchall(self):
        return self.rows


class TrackedRowsLockCursor:
    def __init__(self, records):
        self.records = records
        self.statements = []

    def execute(self, sql, params):
        normalized = " ".join(sql.split())
        self.statements.append((normalized, params))
        if "FROM public.seed_batch_records" in normalized:
            assert params == ("batch-id",)
            self.rows = [
                (table_name, record_id)
                for table_name, ids in self.records.items()
                for record_id in ids
            ]
            return
        for table_name, primary_key in rollback_seed.TABLE_KEYS.items():
            if f"FROM public.{table_name}" in normalized:
                self.rows = [(record_id,) for record_id in params[0]]
                return
        raise AssertionError(f"Unexpected lock SQL: {normalized}")

    def fetchall(self):
        return self.rows


class RollbackStatementCursor:
    def __init__(self, events=None):
        self.statements = []
        self.events = events

    def execute(self, sql, params=None):
        self.statements.append(sql)
        if self.events is not None and sql.lstrip().upper().startswith("DELETE"):
            self.events.append("delete")


class RollbackPurchaseIdentityCursor:
    def __init__(self, purchase_row):
        self.purchase_row = purchase_row
        self.rows = []

    def execute(self, sql, params):
        normalized = " ".join(sql.split())
        if "FROM public.products" in normalized:
            self.rows = [
                (
                    index + 1,
                    product[1],
                    Decimal(product[4]),
                    Decimal(product[5]),
                )
                for index, product in enumerate(seed_development.PRODUCTS)
            ]
        elif "FROM public.users" in normalized:
            self.rows = [
                (1, "demo_admin", "admin"),
                (2, "demo_manager", "manager"),
                (3, "demo_cashier", "cashier"),
            ]
        elif "FROM public.suppliers" in normalized:
            self.rows = [
                (index + 10, supplier[0])
                for index, supplier in enumerate(seed_development.SUPPLIERS)
            ]
        elif "FROM public.purchases" in normalized:
            self.rows = [self.purchase_row]
        else:
            raise AssertionError(f"Unexpected rollback SQL: {normalized}")

    def fetchall(self):
        return self.rows


def test_seed_database_target_accepts_only_named_local_development_database():
    validate_local_test_url(
        "postgresql://test_user@127.0.0.1:5432/smart_inventory_dev"
    )


@pytest.mark.parametrize(
    "database_url",
    [
        "",
        "postgresql://user@db.example.com/smart_inventory_dev",
        "postgresql://user@localhost/postgres",
        "postgresql://user@localhost/smart_inventory",
        "postgresql://user@127.0.0.1/smart_inventory_dev",
        "postgresql://user@127.0.0.1:5433/smart_inventory_dev",
        "postgresql://user@127.0.0.1:5432/smart_inventory_dev?hostaddr=198.51.100.10",
        "postgresql://user@127.0.0.1:5432/smart_inventory_dev?service=remote",
        "postgresql://user@127.0.0.1:5432/smart_inventory_dev?sslmode=require",
        "postgresql://user@127.0.0.1:5432/smart_inventory_dev#remote",
        "sqlite:///smart_inventory_dev",
    ],
)
def test_seed_database_target_rejects_nonlocal_or_unapproved_databases(database_url):
    with pytest.raises(ValueError):
        validate_local_test_url(database_url)


def test_seed_dry_run_reports_plan_without_opening_a_connection(monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        ["seed_development.py", "--dry-run"],
    )
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "postgresql://postgres@127.0.0.1:5432/smart_inventory_dev",
    )
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "1")
    monkeypatch.setenv(
        "SMART_INVENTORY_APPROVED_TEST_DB_ID",
        "smart_inventory_dev",
    )
    monkeypatch.setenv("SEED_BATCH_ID", "pakistani-supermarket-sample-v2")
    for name in (
        "SEED_DEMO_ADMIN_PASSWORD",
        "SEED_DEMO_MANAGER_PASSWORD",
        "SEED_DEMO_CASHIER_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)

    def reject_connection(*args, **kwargs):
        raise AssertionError("dry run must not connect")

    monkeypatch.setattr(seed_development.psycopg2, "connect", reject_connection)
    seed_development.main()

    output = capsys.readouterr().out
    assert "no database connection was opened" in output
    assert "categories=10" in output
    assert "suppliers=8" in output
    assert "customers=30" in output
    assert "products=40" in output
    assert "purchases=12" in output
    assert "purchase_items=72" in output
    assert "sales=42" in output
    assert "sale_items=210" in output


def configure_seed_write_environment(monkeypatch, batch_id):
    monkeypatch.setattr(sys, "argv", ["seed_development.py"])
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "postgresql://postgres@127.0.0.1:5432/smart_inventory_dev",
    )
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "1")
    monkeypatch.setenv(
        "SMART_INVENTORY_APPROVED_TEST_DB_ID",
        "smart_inventory_dev",
    )
    monkeypatch.setenv("SEED_BATCH_ID", batch_id)


def test_seed_rejects_wrong_batch_id_before_connecting(
    monkeypatch,
    capsys,
):
    configure_seed_write_environment(monkeypatch, "unexpected-batch")
    monkeypatch.setattr(
        seed_development.psycopg2,
        "connect",
        lambda *args, **kwargs: pytest.fail("must reject before connecting"),
    )

    with pytest.raises(SystemExit) as exc_info:
        seed_development.main()

    assert exc_info.value.code == 2
    assert "SEED_BATCH_ID must be" in capsys.readouterr().err


def test_seed_rejects_duplicate_demo_passwords_before_connecting(
    monkeypatch,
    capsys,
):
    configure_seed_write_environment(
        monkeypatch,
        "pakistani-supermarket-sample-v2",
    )
    password = "same-demo-password-123"
    monkeypatch.setenv("SEED_DEMO_ADMIN_PASSWORD", password)
    monkeypatch.setenv("SEED_DEMO_MANAGER_PASSWORD", password)
    monkeypatch.setenv("SEED_DEMO_CASHIER_PASSWORD", password)
    monkeypatch.setattr(
        seed_development.psycopg2,
        "connect",
        lambda *args, **kwargs: pytest.fail("must reject before connecting"),
    )

    with pytest.raises(SystemExit) as exc_info:
        seed_development.main()

    assert exc_info.value.code == 2
    output = capsys.readouterr()
    assert "SEED_DEMO_* test passwords must be distinct" in output.err
    assert password not in output.out + output.err


@pytest.mark.parametrize(
    "identity",
    [
        ("postgres", "192.0.2.10", 5432),
        ("smart_inventory_dev", "127.0.0.1", 5433),
        ("other_database", "127.0.0.1", 5432),
        ("smart_inventory_dev", None, 5432),
    ],
)
def test_seed_rejects_wrong_connected_postgres_identity(identity):
    cursor = SeedIdentityCursor(identity)

    with pytest.raises(SystemExit):
        seed_development.verify_connected_target(cursor)

    assert len(cursor.statements) == 1
    assert cursor.statements[0].startswith("SELECT")


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "127.0.0.1/32", "::1"],
)
def test_seed_accepts_actual_loopback_server(address):
    cursor = SeedIdentityCursor(("smart_inventory_dev", address, 5432))

    seed_development.verify_connected_target(cursor)

    assert len(cursor.statements) == 1


def test_seed_verifies_actual_server_before_any_write(monkeypatch):
    configure_seed_write_environment(
        monkeypatch,
        "pakistani-supermarket-sample-v2",
    )
    monkeypatch.setenv("SEED_DEMO_ADMIN_PASSWORD", "admin-password-123")
    monkeypatch.setenv("SEED_DEMO_MANAGER_PASSWORD", "manager-password-456")
    monkeypatch.setenv("SEED_DEMO_CASHIER_PASSWORD", "cashier-password-789")
    cursor = SeedIdentityCursor(
        ("smart_inventory_dev", "203.0.113.12", 5432)
    )
    connection = SeedConnectionStub(cursor)
    connect_options = {}

    def fake_connect(*args, **kwargs):
        connect_options.update(kwargs)
        return connection

    monkeypatch.setattr(
        seed_development.psycopg2,
        "connect",
        fake_connect,
    )

    with pytest.raises(SystemExit):
        seed_development.main()

    assert cursor.statements == [
        "SELECT current_database(), inet_server_addr()::text, "
        "inet_server_port()"
    ]
    assert connect_options["host"] == "127.0.0.1"
    assert connect_options["hostaddr"] == "127.0.0.1"
    assert connect_options["port"] == 5432
    assert connect_options["dbname"] == "smart_inventory_dev"
    assert connection.closed


def test_sample_products_use_valid_relationships_and_pkr_prices():
    categories = set(seed_development.CATEGORIES)
    suppliers = {supplier[0] for supplier in seed_development.SUPPLIERS}
    skus = [product[1] for product in seed_development.PRODUCTS]

    assert len(skus) == len(set(skus)) == 40
    for _, _, category, supplier, cost, sale, reorder in seed_development.PRODUCTS:
        assert category in categories
        assert supplier in suppliers
        assert float(cost) > 0
        assert float(sale) > float(cost)
        assert reorder > 0


def test_seed_stock_tracks_purchase_and_sale_lines_once():
    cursor = SeedInventoryCursor({7: 10})

    def create_transaction():
        seed_development.insert_purchase_item(cursor, 11, 7, 8, Decimal("2.00"))
        seed_development.insert_purchase_item(cursor, 11, 7, 10, Decimal("2.50"))
        seed_development.insert_sale_item(cursor, 21, 7, 2, Decimal("3.00"))
        seed_development.insert_sale_item(cursor, 21, 7, 4, Decimal("3.50"))
        cursor.transaction_exists = True

    assert seed_development.run_if_seed_transaction_missing(
        cursor,
        "SELECT transaction_id FROM seeded_transactions WHERE key=%s",
        ("stable-seed-key",),
        create_transaction,
        lambda _row: None,
    )
    assert cursor.quantities[7] == 22
    assert len(cursor.purchase_items) == 2
    assert len(cursor.sale_items) == 2

    assert not seed_development.run_if_seed_transaction_missing(
        cursor,
        "SELECT transaction_id FROM seeded_transactions WHERE key=%s",
        ("stable-seed-key",),
        create_transaction,
        lambda _row: None,
    )
    assert cursor.quantities[7] == 22
    assert len(cursor.purchase_items) == 2
    assert len(cursor.sale_items) == 2


def test_seed_stock_rejects_sales_that_would_make_inventory_negative():
    cursor = SeedInventoryCursor({7: 2})

    with pytest.raises(RuntimeError, match="Cannot apply seeded stock movement"):
        seed_development.apply_inventory_delta(cursor, 7, -3)

    assert cursor.quantities[7] == 2


def test_existing_purchase_with_missing_item_is_rejected():
    expected_items = [
        (11, 2, Decimal("3.00")),
        (12, 4, Decimal("5.00")),
    ]
    existing_items = [
        {
            "product_id": 11,
            "quantity": 2,
            "unit_cost": Decimal("3.00"),
            "line_total": Decimal("6.00"),
        }
    ]

    with pytest.raises(RuntimeError, match="incomplete or inconsistent"):
        seed_development.assert_existing_transaction_consistent(
            "purchase",
            7,
            Decimal("26.00"),
            expected_items,
            existing_items,
        )


def test_existing_sale_with_missing_item_is_rejected():
    expected_items = [
        (21, 1, Decimal("4.00")),
        (22, 3, Decimal("2.50")),
    ]
    existing_items = [
        {
            "product_id": 21,
            "quantity": 1,
            "unit_price": Decimal("4.00"),
            "line_total": Decimal("4.00"),
        }
    ]

    with pytest.raises(RuntimeError, match="incomplete or inconsistent"):
        seed_development.assert_existing_transaction_consistent(
            "sale",
            9,
            Decimal("11.50"),
            expected_items,
            existing_items,
        )


@pytest.mark.parametrize("transaction_kind", ["purchase", "sale"])
def test_existing_transaction_with_incorrect_header_total_is_rejected(
    transaction_kind,
):
    price_column = "unit_cost" if transaction_kind == "purchase" else "unit_price"
    expected_items = [(31, 2, Decimal("5.00"))]
    existing_items = [
        {
            "product_id": 31,
            "quantity": 2,
            price_column: Decimal("5.00"),
            "line_total": Decimal("10.00"),
        }
    ]

    with pytest.raises(RuntimeError, match="incomplete or inconsistent"):
        seed_development.assert_existing_transaction_consistent(
            transaction_kind,
            13,
            Decimal("9.00"),
            expected_items,
            existing_items,
        )


@pytest.mark.parametrize(
    ("idempotency_key", "parent_owned"),
    [
        (None, True),
        ("smart-inventory-sample-v2-purchase-001", False),
    ],
)
def test_purchase_note_match_without_key_or_batch_ownership_is_rejected(
    idempotency_key,
    parent_owned,
):
    existing = {
        "purchase_id": 71,
        "supplier_id": 12,
        "purchase_date": PURCHASE_EXPECTED_DATE,
        "total_amount": Decimal("6.00"),
        "notes": "SEED-PURCHASE-001",
        "created_by_user_id": 8,
        "idempotency_key": idempotency_key,
    }
    cursor = PurchaseOwnershipCursor(
        existing,
        [(901, 44, 2, Decimal("3.00"), Decimal("6.00"))],
        parent_owned=parent_owned,
    )
    expected_items = [(44, 2, Decimal("3.00"))]

    with pytest.raises(RuntimeError, match="seed|owned"):
        seed_development.validate_existing_purchase(
            cursor,
            existing,
            "pakistani-supermarket-sample-v2",
            "smart-inventory-sample-v2-purchase-001",
            "SEED-PURCHASE-001",
            8,
            12,
            PURCHASE_EXPECTED_DATE,
            expected_items,
        )


def test_purchase_with_missing_item_batch_mapping_is_rejected():
    existing = {
        "purchase_id": 71,
        "supplier_id": 12,
        "purchase_date": PURCHASE_EXPECTED_DATE,
        "total_amount": Decimal("6.00"),
        "notes": "SEED-PURCHASE-001",
        "created_by_user_id": 8,
        "idempotency_key": "smart-inventory-sample-v2-purchase-001",
    }
    cursor = PurchaseOwnershipCursor(
        existing,
        [(901, 44, 2, Decimal("3.00"), Decimal("6.00"))],
        items_owned=False,
    )
    created = []
    tracked = []

    with pytest.raises(RuntimeError, match="items are not completely owned"):
        seed_development.run_if_seed_transaction_missing(
            cursor,
            "SELECT purchase_id, supplier_id, purchase_date, total_amount, "
            "notes, created_by_user_id, idempotency_key FROM public.purchases "
            "WHERE notes=%s OR idempotency_key=%s "
            "ORDER BY purchase_id FOR UPDATE",
            ("SEED-PURCHASE-001", "smart-inventory-sample-v2-purchase-001"),
            lambda: (created.append(True), tracked.append(("purchases", 72))),
            lambda row: seed_development.validate_existing_purchase(
                cursor,
                row,
                "pakistani-supermarket-sample-v2",
                "smart-inventory-sample-v2-purchase-001",
                "SEED-PURCHASE-001",
                8,
                12,
                PURCHASE_EXPECTED_DATE,
                [(44, 2, Decimal("3.00"))],
            ),
        )

    assert created == []
    assert tracked == []
    assert any("FOR KEY SHARE" in statement for statement in cursor.statements)


def test_correctly_owned_intact_purchase_is_skipped():
    existing = {
        "purchase_id": 71,
        "supplier_id": 12,
        "purchase_date": PURCHASE_EXPECTED_DATE,
        "total_amount": Decimal("6.00"),
        "notes": "SEED-PURCHASE-001",
        "created_by_user_id": 8,
        "idempotency_key": "smart-inventory-sample-v2-purchase-001",
    }
    cursor = PurchaseOwnershipCursor(
        existing,
        [(901, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )

    skipped = seed_development.run_if_seed_transaction_missing(
        cursor,
        "SELECT purchase_id, supplier_id, purchase_date, total_amount, "
        "notes, created_by_user_id, idempotency_key FROM public.purchases "
        "WHERE notes=%s OR idempotency_key=%s "
        "ORDER BY purchase_id FOR UPDATE",
        (
            "SEED-PURCHASE-001",
            "smart-inventory-sample-v2-purchase-001",
        ),
        lambda: pytest.fail("owned purchase must not be duplicated"),
        lambda row: seed_development.validate_existing_purchase(
            cursor,
            row,
            "pakistani-supermarket-sample-v2",
            "smart-inventory-sample-v2-purchase-001",
            "SEED-PURCHASE-001",
            8,
            12,
            PURCHASE_EXPECTED_DATE,
            [(44, 2, Decimal("3.00"))],
        ),
    )

    assert skipped is False
    assert any("FOR UPDATE" in statement for statement in cursor.statements)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("created_by_user_id", 99),
        ("supplier_id", 13),
        ("purchase_date", datetime(2025, 1, 6, 13, 0, tzinfo=timezone.utc)),
        ("notes", "modified-note"),
    ],
)
def test_purchase_identity_conflicts_are_rejected_without_create_or_tracking(
    field,
    value,
):
    purchase_key = "smart-inventory-sample-v2-purchase-001"
    existing = {
        "purchase_id": 72,
        "supplier_id": 12,
        "purchase_date": PURCHASE_EXPECTED_DATE,
        "total_amount": Decimal("6.00"),
        "notes": "SEED-PURCHASE-001",
        "created_by_user_id": 8,
        "idempotency_key": purchase_key,
    }
    existing[field] = value
    cursor = PurchaseOwnershipCursor(
        existing,
        [(902, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )
    created = []
    tracked = []

    def create_purchase():
        created.append(True)
        tracked.append(("purchases", 73))

    with pytest.raises(RuntimeError, match="expected owner|supplier|date|note"):
        seed_development.run_if_seed_transaction_missing(
            cursor,
            "SELECT purchase_id, supplier_id, purchase_date, total_amount, "
            "notes, created_by_user_id, idempotency_key FROM public.purchases "
            "WHERE notes=%s OR idempotency_key=%s "
            "ORDER BY purchase_id FOR UPDATE",
            ("SEED-PURCHASE-001", purchase_key),
            create_purchase,
            lambda row: seed_development.validate_existing_purchase(
                cursor,
                row,
                "pakistani-supermarket-sample-v2",
                purchase_key,
                "SEED-PURCHASE-001",
                8,
                12,
                PURCHASE_EXPECTED_DATE,
                [(44, 2, Decimal("3.00"))],
            ),
        )

    lookup_sql, lookup_params = cursor.calls[0]
    assert "idempotency_key=%s" in lookup_sql
    assert "created_by_user_id=%s AND idempotency_key" not in lookup_sql
    assert lookup_params == ("SEED-PURCHASE-001", purchase_key)
    assert created == []
    assert tracked == []


def test_ambiguous_purchase_conflicts_are_rejected_without_create_or_tracking():
    purchase_key = "smart-inventory-sample-v2-purchase-001"
    candidates = [
        {
            "purchase_id": 72,
            "supplier_id": 12,
            "purchase_date": PURCHASE_EXPECTED_DATE,
            "total_amount": Decimal("6.00"),
            "notes": "SEED-PURCHASE-001",
            "created_by_user_id": 99,
            "idempotency_key": "other-key",
        },
        {
            "purchase_id": 73,
            "supplier_id": 12,
            "purchase_date": PURCHASE_EXPECTED_DATE,
            "total_amount": Decimal("6.00"),
            "notes": "modified-note",
            "created_by_user_id": 8,
            "idempotency_key": purchase_key,
        },
    ]
    cursor = PurchaseOwnershipCursor(
        candidates,
        [(903, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )
    created = []
    tracked = []

    with pytest.raises(RuntimeError, match="Multiple existing transactions"):
        seed_development.run_if_seed_transaction_missing(
            cursor,
            "SELECT purchase_id, supplier_id, purchase_date, total_amount, "
            "notes, created_by_user_id, idempotency_key FROM public.purchases "
            "WHERE notes=%s OR idempotency_key=%s "
            "ORDER BY purchase_id FOR UPDATE",
            ("SEED-PURCHASE-001", purchase_key),
            lambda: (
                created.append(True),
                tracked.append(("purchases", 74)),
            ),
            lambda _row: pytest.fail("ambiguous candidates must not be adopted"),
        )

    assert created == []
    assert tracked == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("user_id", 99),
        ("customer_id", 13),
        ("payment_method", "modified"),
    ],
)
def test_sale_identity_conflicts_are_rejected_without_create_or_tracking(
    field,
    value,
):
    sale_key = "smart-inventory-sample-v2-sale-001"
    existing = {
        "sale_id": 72,
        "customer_id": 12,
        "user_id": 8,
        "payment_method": "Cash",
        "total_amount": Decimal("6.00"),
        "idempotency_key": sale_key,
    }
    existing[field] = value
    cursor = SaleOwnershipCursor(
        existing,
        [(902, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )
    created = []
    tracked = []

    def create_sale():
        created.append(True)
        tracked.append(("sales", 73))

    with pytest.raises(RuntimeError, match="expected seed identity"):
        seed_development.run_if_seed_sale_missing(
            cursor,
            "pakistani-supermarket-sample-v2",
            sale_key,
            8,
            12,
            "Cash",
            [(44, 2, Decimal("3.00"))],
            create_sale,
        )

    lookup_sql, lookup_params = cursor.calls[0]
    assert "WHERE idempotency_key=%s" in lookup_sql
    assert "user_id=%s" not in lookup_sql
    assert lookup_params == (sale_key,)
    assert created == []
    assert tracked == []


def test_ambiguous_sale_matches_across_owners_are_rejected():
    sale_key = "smart-inventory-sample-v2-sale-001"
    candidates = [
        {
            "sale_id": 72,
            "customer_id": 12,
            "user_id": 8,
            "payment_method": "Cash",
            "total_amount": Decimal("6.00"),
            "idempotency_key": sale_key,
        },
        {
            "sale_id": 73,
            "customer_id": 12,
            "user_id": 99,
            "payment_method": "Cash",
            "total_amount": Decimal("6.00"),
            "idempotency_key": sale_key,
        },
    ]
    cursor = SaleOwnershipCursor(
        candidates,
        [(903, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )
    created = []
    tracked = []

    with pytest.raises(RuntimeError, match="Multiple existing transactions"):
        seed_development.run_if_seed_sale_missing(
            cursor,
            "pakistani-supermarket-sample-v2",
            sale_key,
            8,
            12,
            "Cash",
            [(44, 2, Decimal("3.00"))],
            lambda: (
                created.append(True),
                tracked.append(("sales", 74)),
            ),
        )

    assert created == []
    assert tracked == []


def test_sale_with_missing_item_batch_mapping_is_rejected_without_create():
    sale_key = "smart-inventory-sample-v2-sale-001"
    existing = {
        "sale_id": 72,
        "customer_id": 12,
        "user_id": 8,
        "payment_method": "Cash",
        "total_amount": Decimal("6.00"),
        "idempotency_key": sale_key,
    }
    cursor = SaleOwnershipCursor(
        existing,
        [(904, 44, 2, Decimal("3.00"), Decimal("6.00"))],
        items_owned=False,
    )
    created = []

    with pytest.raises(RuntimeError, match="items are not completely owned"):
        seed_development.run_if_seed_sale_missing(
            cursor,
            "pakistani-supermarket-sample-v2",
            sale_key,
            8,
            12,
            "Cash",
            [(44, 2, Decimal("3.00"))],
            lambda: created.append(True),
        )

    assert created == []


def test_correctly_owned_intact_sale_is_skipped():
    sale_key = "smart-inventory-sample-v2-sale-001"
    existing = {
        "sale_id": 72,
        "customer_id": 12,
        "user_id": 8,
        "payment_method": "Cash",
        "total_amount": Decimal("6.00"),
        "idempotency_key": sale_key,
    }
    cursor = SaleOwnershipCursor(
        existing,
        [(905, 44, 2, Decimal("3.00"), Decimal("6.00"))],
    )

    skipped = seed_development.run_if_seed_sale_missing(
        cursor,
        "pakistani-supermarket-sample-v2",
        sale_key,
        8,
        12,
        "Cash",
        [(44, 2, Decimal("3.00"))],
        lambda: pytest.fail("owned sale must not be duplicated"),
    )

    assert skipped is False
    assert any("FOR UPDATE" in statement for statement in cursor.statements)
    assert any("FOR KEY SHARE" in statement for statement in cursor.statements)


def test_existing_transaction_is_validated_before_idempotent_skip():
    cursor = SeedInventoryCursor({7: 10}, transaction_exists=True)
    validation_calls = []

    def reject_existing(_row):
        validation_calls.append(True)
        raise RuntimeError("existing transaction is incomplete")

    with pytest.raises(RuntimeError, match="incomplete"):
        seed_development.run_if_seed_transaction_missing(
            cursor,
            "SELECT transaction_id FROM seeded_transactions WHERE key=%s",
            ("stable-seed-key",),
            lambda: pytest.fail("must not create a duplicate"),
            reject_existing,
        )

    assert validation_calls == [True]


def test_transaction_integrity_checker_accepts_tuple_cursor_rows():
    cursor = TupleTransactionCursor(
        [(31, 2, Decimal("5.00"), Decimal("10.00"))]
    )

    seed_development.validate_existing_transaction(
        cursor,
        "purchase",
        19,
        Decimal("10.00"),
        [(31, 2, Decimal("5.00"))],
    )


def test_category_matching_normalizes_case_and_whitespace():
    cursor = SeedCategoryCursor(
        [{"category_id": 42, "name": "  dAiRy  "}]
    )
    tracked_categories = []

    category_ids = seed_development.resolve_seed_categories(
        cursor,
        lambda table, record_id: tracked_categories.append((table, record_id)),
    )

    assert category_ids["Dairy"] == 42
    assert "Dairy" not in cursor.inserted_names
    assert ("categories", 42) not in tracked_categories
    assert cursor.categories[0]["name"] == "  dAiRy  "


def test_category_matching_rejects_ambiguous_normalized_rows():
    cursor = SeedCategoryCursor(
        [
            {"category_id": 42, "name": "Dairy"},
            {"category_id": 43, "name": " dairy "},
        ]
    )

    with pytest.raises(RuntimeError, match="ambiguous mapping"):
        seed_development.resolve_seed_categories(cursor, lambda *_: None)

    assert cursor.inserted_names == []


@pytest.mark.parametrize(
    "test_url",
    [
        "postgresql://user@db.example.com:5432/smart_inventory_dev",
        "postgresql://user@127.0.0.1:5432/postgres",
        "postgresql://user@127.0.0.1:5433/smart_inventory_dev",
    ],
)
def test_validator_rejects_wrong_host_database_or_port_before_connecting(
    test_url,
):
    with pytest.raises(SystemExit):
        validate_seed.validate_configuration(
            test_url,
            "development",
            True,
            "smart_inventory_dev",
            "pakistani-supermarket-sample-v2",
        )


def test_validator_opens_read_only_connection_before_queries(monkeypatch):
    connection = ReadOnlyConnectionStub()
    connect_args = {}

    def fake_connect(test_url, **kwargs):
        connect_args["test_url"] = test_url
        connect_args.update(kwargs)
        return connection

    monkeypatch.setattr(validate_seed.psycopg2, "connect", fake_connect)

    result = validate_seed.open_read_only_connection(
        "postgresql://postgres@127.0.0.1:5432/smart_inventory_dev"
    )

    assert result is connection
    assert connection.session_options == {
        "readonly": True,
        "autocommit": False,
    }
    assert connect_args["host"] == "127.0.0.1"
    assert connect_args["hostaddr"] == "127.0.0.1"
    assert connect_args["port"] == 5432
    assert connect_args["dbname"] == "smart_inventory_dev"
    assert "default_transaction_read_only=on" in connect_args["options"]


@pytest.mark.parametrize(
    "identity",
    [
        ("unexpected_db", "127.0.0.1/32", 5432, "on"),
        ("smart_inventory_dev", "192.0.2.10/32", 5432, "on"),
        ("smart_inventory_dev", "127.0.0.1/32", 5433, "on"),
        ("smart_inventory_dev", "127.0.0.1/32", 5432, "off"),
    ],
)
def test_validator_rejects_unexpected_connected_identity_or_read_only_state(
    identity,
):
    cursor = ValidationIdentityCursor(identity)

    with pytest.raises(SystemExit):
        validate_seed.verify_connection_target(cursor)

    assert len(cursor.statements) == 1
    assert cursor.statements[0].lstrip().startswith("SELECT")


@pytest.mark.parametrize("address", ["127.0.0.1/32", "::1/128"])
def test_validator_accepts_actual_loopback_server(address):
    cursor = ValidationIdentityCursor(
        ("smart_inventory_dev", address, 5432, "on")
    )

    validate_seed.verify_connection_target(cursor)

    assert len(cursor.statements) == 1


def test_rollback_requires_explicit_approval(capsys):
    with pytest.raises(SystemExit):
        rollback_seed.validate_configuration(
            "postgresql://postgres@127.0.0.1:5432/smart_inventory_dev",
            "development",
            True,
            False,
            "smart_inventory_dev",
            "pakistani-supermarket-sample-v2",
        )
    assert "SMART_INVENTORY_ALLOW_SEED_ROLLBACK" in capsys.readouterr().err


def test_rollback_stops_when_records_have_external_references():
    cursor = ExternalReferenceCursor(reference_count=1)

    with pytest.raises(RuntimeError, match="outside this batch"):
        rollback_seed.reject_external_references(
            cursor,
            "products",
            "p",
            "product_id",
            "category_id",
            [77],
            "products",
            "pakistani-supermarket-sample-v2",
        )

    assert len(cursor.statements) == 1
    assert cursor.statements[0].lstrip().startswith("SELECT")


def test_rollback_refuses_transactions_that_changed_preexisting_inventory():
    cursor = StockOwnershipCursor(product_ids=[51, 52])
    records = {"purchases": [100], "sales": [200]}

    with pytest.raises(RuntimeError, match="pre-existing inventory"):
        rollback_seed.verify_transaction_inventory_ownership(
            cursor,
            records,
            owned_inventory_product_ids={51},
        )

    assert cursor.statement.lstrip().startswith("SELECT")


def test_rollback_rejects_inventory_quantity_changed_after_seeding():
    cursor = InventoryOwnershipCursor(quantity=14)
    records = {
        "products": [55],
        "inventory": [80],
        "purchases": [100],
        "sales": [200],
    }

    with pytest.raises(RuntimeError, match="quantity changed after seeding"):
        rollback_seed.verify_tracked_inventory(
            cursor,
            records,
            "batch-time",
        )


def test_rollback_accepts_only_expected_post_seed_inventory_quantity():
    cursor = InventoryOwnershipCursor(quantity=13)
    records = {
        "products": [55],
        "inventory": [80],
        "purchases": [100],
        "sales": [200],
    }

    assert rollback_seed.verify_tracked_inventory(
        cursor,
        records,
        "batch-time",
    ) == {55}


def test_rollback_rejects_inventory_without_reliable_initial_quantity():
    cursor = InventoryOwnershipCursor(quantity=13)
    records = {
        "products": [],
        "inventory": [80],
        "purchases": [100],
        "sales": [200],
    }

    with pytest.raises(RuntimeError, match="pre-existing product"):
        rollback_seed.verify_tracked_inventory(
            cursor,
            records,
            "batch-time",
        )


def test_rollback_rejects_changed_demo_user_password_hash():
    cursor = UserHashCursor([(9, "changed-hash")])

    with pytest.raises(RuntimeError, match="password hash changed"):
        rollback_seed.verify_demo_user_password_hashes(
            cursor,
            {"users": [9]},
            {9: "recorded-hash"},
        )

    assert "password_hash" in cursor.statements[0]


def test_rollback_rejects_demo_user_without_hash_ownership_metadata():
    cursor = UserHashCursor([])

    with pytest.raises(RuntimeError, match="without recorded"):
        rollback_seed.verify_demo_user_password_hashes(
            cursor,
            {"users": [9]},
            None,
        )

    assert cursor.statements == []


def test_rollback_locks_only_batch_mappings_and_tracked_rows():
    records = {table_name: [] for table_name in rollback_seed.TABLE_KEYS}
    records["products"] = [3]
    records["inventory"] = [8]
    cursor = TrackedRowsLockCursor(records)

    rollback_seed.lock_tracked_rows(cursor, "batch-id", records)

    assert len(cursor.statements) == 3
    assert all("FOR UPDATE" in sql for sql, _ in cursor.statements)
    assert cursor.statements[1][1] == ([8],)
    assert cursor.statements[2][1] == ([3],)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("supplier_id", 999),
        (
            "purchase_date",
            PURCHASE_EXPECTED_DATE + timedelta(seconds=1),
        ),
    ],
)
def test_rollback_rejects_purchase_with_changed_supplier_or_date(
    field,
    replacement,
    monkeypatch,
):
    supplier_ids = {
        supplier[0]: index + 10
        for index, supplier in enumerate(seed_development.SUPPLIERS)
    }
    batch_created_at = PURCHASE_BATCH_CREATED_AT
    expected_date = seed_development.sample_purchase_date(
        batch_created_at,
        0,
    )
    purchase_row = [
        91,
        supplier_ids[seed_development.SUPPLIERS[0][0]],
        expected_date,
        "smart-inventory-sample-v2-purchase-001",
        seed_development.PURCHASE_NOTES[0],
        2,
        Decimal("100.00"),
    ]
    purchase_row[
        1 if field == "supplier_id" else 2
    ] = replacement
    cursor = RollbackPurchaseIdentityCursor(purchase_row)
    monkeypatch.setattr(
        seed_development,
        "validate_existing_transaction",
        lambda *_: None,
    )

    with pytest.raises(RuntimeError, match="expected seed identity"):
        rollback_seed.verify_tracked_transactions(
            cursor,
            {"purchases": [91], "sales": []},
            batch_created_at,
        )


def test_rollback_rejects_changed_batch_mapping_before_locking_entities():
    records = {table_name: [] for table_name in rollback_seed.TABLE_KEYS}
    records["products"] = [3]
    cursor = TrackedRowsLockCursor(records)
    cursor.records = {
        table_name: record_ids.copy()
        for table_name, record_ids in records.items()
    }
    cursor.records["products"] = [4]

    with pytest.raises(RuntimeError, match="mappings changed"):
        rollback_seed.lock_tracked_rows(cursor, "batch-id", records)

    assert len(cursor.statements) == 1
    assert "FOR UPDATE" in cursor.statements[0][0]


def test_rollback_performs_no_deletes_when_inventory_ownership_fails(
    monkeypatch,
):
    records = {table_name: [] for table_name in rollback_seed.TABLE_KEYS}
    cursor = RollbackStatementCursor()
    monkeypatch.setattr(rollback_seed, "lock_tracked_rows", lambda *_: None)
    monkeypatch.setattr(
        rollback_seed,
        "verify_demo_user_password_hashes",
        lambda *_: None,
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_entity_ownership",
        lambda *_: None,
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_transactions",
        lambda *_: None,
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_item_parents",
        lambda *_: None,
    )

    def reject_inventory(*_):
        raise RuntimeError("inventory ownership mismatch")

    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_inventory",
        reject_inventory,
    )

    with pytest.raises(RuntimeError, match="inventory ownership mismatch"):
        rollback_seed.verify_and_delete_batch(
            cursor,
            "batch-id",
            records,
            "batch-time",
            None,
        )

    assert not any(
        statement.lstrip().upper().startswith("DELETE")
        for statement in cursor.statements
    )


def test_rollback_locks_rows_before_checks_and_deletes(monkeypatch):
    events = []
    records = {table_name: [] for table_name in rollback_seed.TABLE_KEYS}
    cursor = RollbackStatementCursor(events)
    monkeypatch.setattr(
        rollback_seed,
        "lock_tracked_rows",
        lambda *_: events.append("lock"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_demo_user_password_hashes",
        lambda *_: events.append("user-check"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_entity_ownership",
        lambda *_: events.append("entity-check"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_transactions",
        lambda *_: events.append("transaction-check"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_item_parents",
        lambda *_: events.append("item-check"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_tracked_inventory",
        lambda *_: events.append("inventory-check") or set(),
    )
    monkeypatch.setattr(
        rollback_seed,
        "verify_transaction_inventory_ownership",
        lambda *_: events.append("stock-check"),
    )
    monkeypatch.setattr(
        rollback_seed,
        "reject_external_references",
        lambda *_: events.append("reference-check"),
    )

    rollback_seed.verify_and_delete_batch(
        cursor,
        "batch-id",
        records,
        "batch-time",
        None,
    )

    assert events[0] == "lock"
    assert events[-1] == "delete"
    last_reference_check = max(
        index
        for index, event in enumerate(events)
        if event == "reference-check"
    )
    assert events.index("delete") > last_reference_check
    assert cursor.statements[-1].startswith("DELETE FROM public.seed_batches")
