import os
from pathlib import Path

import pytest
import psycopg2


pytestmark = pytest.mark.integration


@pytest.mark.skipif(
    os.getenv("TEST_DATABASE_URL") is None
    or os.getenv("TEST_DATABASE_ALLOW_INTEGRATION") != "1",
    reason="Requires an explicit separate TEST_DATABASE_URL",
)
def test_separate_database_migration_and_transaction_contract():
    database_url = os.environ["TEST_DATABASE_URL"]
    if "neon.tech" in database_url.lower():
        pytest.skip("Neon URLs are disallowed unless this test suite is explicitly reclassified.")

    conn = psycopg2.connect(database_url, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TEMP TABLE users (
                    user_id BIGSERIAL PRIMARY KEY,
                    username VARCHAR(60) UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role VARCHAR(10) NOT NULL DEFAULT 'cashier'
                        CHECK (role IN ('admin', 'manager', 'cashier')),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            cur.execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES ('integration-admin', 'test-placeholder-hash', 'admin')"
            )
            migration = (
                Path(__file__).resolve().parents[1]
                / "database"
                / "migrations"
                / "001_role_compatibility.sql"
            ).read_text(encoding="utf-8")
            cur.execute(migration)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users")
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT role FROM users")
            assert cur.fetchone()[0] == "admin"
    finally:
        conn.close()


@pytest.mark.skipif(
    os.getenv("TEST_DATABASE_URL") is None
    or os.getenv("TEST_DATABASE_ALLOW_INTEGRATION") != "1",
    reason="Requires an explicit separate TEST_DATABASE_URL",
)
def test_purchase_transaction_rolls_back_item_stock_and_total():
    database_url = os.environ["TEST_DATABASE_URL"]
    if "neon.tech" in database_url.lower():
        pytest.skip("Neon URLs are disallowed unless this test suite is explicitly reclassified.")

    conn = psycopg2.connect(database_url, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TEMP TABLE purchases (
                    purchase_id BIGSERIAL PRIMARY KEY,
                    total_amount NUMERIC(12,2) NOT NULL DEFAULT 0
                )
            """)
            cur.execute("""
                CREATE TEMP TABLE products (
                    product_id BIGSERIAL PRIMARY KEY
                )
            """)
            cur.execute("""
                CREATE TEMP TABLE purchase_items (
                    purchase_item_id BIGSERIAL PRIMARY KEY,
                    purchase_id BIGINT NOT NULL REFERENCES purchases(purchase_id),
                    product_id BIGINT NOT NULL REFERENCES products(product_id),
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    unit_cost NUMERIC(12,2) NOT NULL CHECK (unit_cost >= 0),
                    line_total NUMERIC(12,2) GENERATED ALWAYS AS (quantity * unit_cost) STORED
                )
            """)
            cur.execute("""
                CREATE TEMP TABLE inventory (
                    product_id BIGINT PRIMARY KEY,
                    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0)
                )
            """)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("INSERT INTO purchases DEFAULT VALUES RETURNING purchase_id")
            purchase_id = cur.fetchone()[0]
            cur.execute("INSERT INTO products DEFAULT VALUES RETURNING product_id")
            product_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO inventory (product_id, quantity) VALUES (%s, 2)",
                (product_id,),
            )
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SAVEPOINT purchase_integration")
            try:
                cur.execute(
                    "SELECT purchase_id FROM purchases "
                    "WHERE purchase_id = %s FOR UPDATE",
                    (purchase_id,),
                )
                cur.execute(
                    "SELECT product_id FROM products "
                    "WHERE product_id = %s FOR UPDATE",
                    (product_id,),
                )
                cur.execute(
                    "SELECT quantity FROM inventory "
                    "WHERE product_id = %s FOR UPDATE",
                    (product_id,),
                )

                cur.execute(
                    "INSERT INTO purchase_items "
                    "(purchase_id, product_id, quantity, unit_cost) "
                    "VALUES (%s, %s, 3, 10)",
                    (purchase_id, product_id),
                )
                cur.execute(
                    "INSERT INTO inventory (product_id, quantity) VALUES (%s, 3) "
                    "ON CONFLICT (product_id) "
                    "DO UPDATE SET quantity = inventory.quantity + EXCLUDED.quantity",
                    (product_id,),
                )
                cur.execute(
                    "UPDATE purchases SET total_amount = ("
                    "SELECT COALESCE(SUM(line_total), 0) "
                    "FROM purchase_items WHERE purchase_id = %s"
                    ") WHERE purchase_id = %s",
                    (purchase_id, purchase_id),
                )
                raise RuntimeError("forced rollback")
            except RuntimeError as exc:
                assert str(exc) == "forced rollback"
                cur.execute("ROLLBACK TO SAVEPOINT purchase_integration")

            cur.execute("SELECT COUNT(*) FROM purchase_items")
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT quantity FROM inventory WHERE product_id = %s",
                (product_id,),
            )
            assert cur.fetchone()[0] == 2
            cur.execute(
                "SELECT total_amount FROM purchases WHERE purchase_id = %s",
                (purchase_id,),
            )
            assert cur.fetchone()[0] == 0
        conn.commit()
    finally:
        conn.close()
