"""Apply checkout and seed-tracking migrations to an approved local test DB."""

import os
import sys
from pathlib import Path

import psycopg2
from database_safety import validate_local_test_url


ROOT = Path(__file__).resolve().parent
MIGRATIONS = (
    "002_checkout_idempotency.sql",
    "003_seed_batches.sql",
)


def refuse(message: str) -> None:
    print(f"Refusing migration: {message}", file=sys.stderr)
    raise SystemExit(2)


test_url = os.getenv("TEST_DATABASE_URL", "").strip()
allow = os.getenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "").strip() == "1"
environment = os.getenv("ENVIRONMENT", "").strip().lower()
approved_database_id = os.getenv("SMART_INVENTORY_APPROVED_TEST_DB_ID", "").strip()

if not test_url or environment not in {"development", "test", "dev"} or not allow:
    refuse(
        "require TEST_DATABASE_URL, development/test ENVIRONMENT, "
        "and test-write approval flag"
    )
if "neon.tech" in test_url.lower():
    refuse("Neon targets are disallowed")
try:
    validate_local_test_url(test_url)
except ValueError as exc:
    refuse(str(exc))
if not approved_database_id:
    refuse("SMART_INVENTORY_APPROVED_TEST_DB_ID is required")

conn = psycopg2.connect(test_url, connect_timeout=10)
try:
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != approved_database_id:
                refuse("approved test database identity mismatch")

            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema='public'
                  AND table_name IN (
                      'categories', 'suppliers', 'customers', 'users',
                      'products', 'inventory', 'purchases',
                      'purchase_items', 'sales', 'sale_items'
                  )
                """
            )
            existing_tables = {row[0] for row in cur.fetchall()}
            required_tables = {
                "categories",
                "suppliers",
                "customers",
                "users",
                "products",
                "inventory",
                "purchases",
                "purchase_items",
                "sales",
                "sale_items",
            }
            if existing_tables != required_tables:
                refuse(
                    "the base schema is incomplete; initialize and verify "
                    "the isolated development database first"
                )

            for migration_name in MIGRATIONS:
                migration_sql = (ROOT / "migrations" / migration_name).read_text(
                    encoding="utf-8"
                )
                cur.execute(migration_sql)
                print(f"Applied {migration_name}")
    print("Development database migrations completed.")
finally:
    conn.close()
