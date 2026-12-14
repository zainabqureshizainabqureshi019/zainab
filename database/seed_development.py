"""Seed repeatable Pakistani supermarket sample data into an approved local DB."""

import argparse
import os
import sys
from collections.abc import Mapping
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable
from urllib.parse import urlparse

import psycopg2
from passlib.context import CryptContext
from psycopg2.extras import RealDictCursor

if __package__:
    from .database_safety import (
        EXPECTED_DATABASE,
        EXPECTED_HOST,
        EXPECTED_PORT,
        EXPECTED_SEED_BATCH_ID,
        is_loopback_address,
        validate_local_test_url,
    )
else:
    from database_safety import (
        EXPECTED_DATABASE,
        EXPECTED_HOST,
        EXPECTED_PORT,
        EXPECTED_SEED_BATCH_ID,
        is_loopback_address,
        validate_local_test_url,
    )


def refuse(message: str) -> None:
    print(f"Refusing seed operation: {message}", file=sys.stderr)
    raise SystemExit(2)


def verify_connected_target(cursor) -> None:
    cursor.execute(
        """
        SELECT current_database(),
               inet_server_addr()::text,
               inet_server_port()
        """
    )
    database, address, port = cursor.fetchone()

    if (
        database != EXPECTED_DATABASE
        or not is_loopback_address(address)
        or port != EXPECTED_PORT
    ):
        refuse("connected PostgreSQL server does not match the approved local target")


CATEGORIES = (
    "Dairy",
    "Beverages",
    "Snacks",
    "Personal Care",
    "Household",
    "Rice & Staples",
    "Cooking Essentials",
    "Spices & Condiments",
    "Frozen Foods",
    "Bakery",
)

SUPPLIERS = (
    ("Fresh Supply Co.", "+92-300-555-0101", "Shahrah-e-Faisal, Karachi"),
    ("National Foods Distributor", "+92-300-555-0102", "Sundar Industrial Estate, Lahore"),
    ("Punjab Dairy & Chilled", "+92-300-555-0103", "Multan Road, Lahore"),
    ("Indus Beverages Supply", "+92-300-555-0104", "SITE Area, Karachi"),
    ("PakCare Consumer Goods", "+92-300-555-0105", "I-9 Industrial Area, Islamabad"),
    ("Ravi Home Essentials", "+92-300-555-0106", "Faisalabad Road, Lahore"),
    ("Khyber Staples Wholesale", "+92-300-555-0107", "Hayatabad, Peshawar"),
    ("Coastal Frozen Foods", "+92-300-555-0108", "Port Qasim, Karachi"),
)

CUSTOMERS = (
    ("Seed Customer A", "+92-300-700-0001"),
    ("Seed Customer B", "+92-300-700-0002"),
    ("Seed Customer C", "+92-300-700-0003"),
    ("Seed Customer D", "+92-300-700-0004"),
    ("Seed Customer E", "+92-300-700-0005"),
    ("Seed Customer F", "+92-300-700-0006"),
    ("Seed Customer G", "+92-300-700-0007"),
    ("Seed Customer H", "+92-300-700-0008"),
    ("Seed Customer I", "+92-300-700-0009"),
    ("Seed Customer J", "+92-300-700-0010"),
    ("Ayesha Khan - Sample", "+92-300-700-0011"),
    ("Ahmed Ali - Sample", "+92-300-700-0012"),
    ("Fatima Hussain - Sample", "+92-300-700-0013"),
    ("Hamza Malik - Sample", "+92-300-700-0014"),
    ("Zainab Ahmed - Sample", "+92-300-700-0015"),
    ("Bilal Sheikh - Sample", "+92-300-700-0016"),
    ("Maryam Iqbal - Sample", "+92-300-700-0017"),
    ("Usman Raza - Sample", "+92-300-700-0018"),
    ("Sana Tariq - Sample", "+92-300-700-0019"),
    ("Hassan Mahmood - Sample", "+92-300-700-0020"),
    ("Noor Fatima - Sample", "+92-300-700-0021"),
    ("Omar Farooq - Sample", "+92-300-700-0022"),
    ("Hira Javed - Sample", "+92-300-700-0023"),
    ("Danish Qureshi - Sample", "+92-300-700-0024"),
    ("Iqra Yousaf - Sample", "+92-300-700-0025"),
    ("Saad Butt - Sample", "+92-300-700-0026"),
    ("Mehwish Aslam - Sample", "+92-300-700-0027"),
    ("Talha Nawaz - Sample", "+92-300-700-0028"),
    ("Anum Siddiqui - Sample", "+92-300-700-0029"),
    ("Farhan Akhtar - Sample", "+92-300-700-0030"),
)

# name, SKU, category, supplier, cost price, sale price, reorder level
PRODUCTS = (
    ("Fresh Milk 1 Litre", "SEED-MILK", "Dairy", "Fresh Supply Co.", "225", "260", 12),
    ("Full Cream Milk 1 Litre", "SEED-MILK-FC", "Dairy", "Punjab Dairy & Chilled", "245", "285", 10),
    ("Plain Yogurt 1 Kg", "SEED-YOGURT", "Dairy", "Punjab Dairy & Chilled", "280", "330", 10),
    ("Farm Eggs Dozen", "SEED-EGGS", "Dairy", "Fresh Supply Co.", "310", "360", 12),
    ("Salted Butter 200 g", "SEED-BUTTER", "Dairy", "Punjab Dairy & Chilled", "390", "455", 8),
    ("Basmati Rice 5 Kg", "SEED-RICE", "Rice & Staples", "Khyber Staples Wholesale", "1450", "1690", 8),
    ("Super Kernel Basmati 1 Kg", "SEED-RICE-1KG", "Rice & Staples", "Khyber Staples Wholesale", "360", "420", 12),
    ("Wheat Flour Atta 10 Kg", "SEED-FLOUR", "Rice & Staples", "Khyber Staples Wholesale", "1050", "1190", 10),
    ("Gram Flour Besan 1 Kg", "SEED-BESAN", "Rice & Staples", "Khyber Staples Wholesale", "310", "370", 8),
    ("White Sugar 5 Kg", "SEED-SUGAR", "Rice & Staples", "Khyber Staples Wholesale", "780", "890", 10),
    ("Cooking Oil 1 Litre", "SEED-OIL", "Cooking Essentials", "Fresh Supply Co.", "545", "610", 12),
    ("Banaspati Ghee 1 Kg", "SEED-GHEE", "Cooking Essentials", "National Foods Distributor", "570", "640", 10),
    ("Daal Chana 1 Kg", "SEED-CHANA", "Rice & Staples", "Khyber Staples Wholesale", "330", "390", 10),
    ("Red Lentils Masoor 1 Kg", "SEED-MASOOR", "Rice & Staples", "Khyber Staples Wholesale", "360", "425", 8),
    ("Black Tea 190 g", "SEED-TEA", "Beverages", "National Foods Distributor", "520", "610", 10),
    ("Green Tea 100 g", "SEED-GREEN-TEA", "Beverages", "National Foods Distributor", "390", "465", 8),
    ("Mango Nectar 1 Litre", "SEED-JUICE", "Beverages", "Indus Beverages Supply", "185", "230", 12),
    ("Cola Drink 1.5 Litre", "SEED-COLA", "Beverages", "Indus Beverages Supply", "145", "180", 15),
    ("Bottled Water 1.5 Litre", "SEED-WATER", "Beverages", "Indus Beverages Supply", "58", "75", 20),
    ("Orange Drink 250 ml", "SEED-ORANGE-DRINK", "Beverages", "Indus Beverages Supply", "42", "55", 18),
    ("Tea Biscuits 300 g", "SEED-BISCUITS", "Snacks", "National Foods Distributor", "145", "185", 14),
    ("Chocolate Sandwich Biscuits", "SEED-CHOC-BISCUITS", "Snacks", "National Foods Distributor", "105", "140", 12),
    ("Potato Chips Salted 50 g", "SEED-CHIPS", "Snacks", "National Foods Distributor", "65", "90", 16),
    ("Roasted Salted Peanuts 100 g", "SEED-PEANUTS", "Snacks", "National Foods Distributor", "115", "155", 10),
    ("Instant Noodles Pack", "SEED-NOODLES", "Snacks", "National Foods Distributor", "72", "95", 18),
    ("Biryani Masala 50 g", "SEED-BIRYANI-MASALA", "Spices & Condiments", "National Foods Distributor", "130", "175", 10),
    ("Red Chilli Powder 100 g", "SEED-CHILLI", "Spices & Condiments", "National Foods Distributor", "145", "195", 8),
    ("Tomato Ketchup 500 g", "SEED-KETCHUP", "Spices & Condiments", "National Foods Distributor", "260", "325", 8),
    ("Mayonnaise 500 ml", "SEED-MAYO", "Spices & Condiments", "National Foods Distributor", "350", "430", 8),
    ("Bath Soap 135 g", "SEED-SOAP", "Personal Care", "PakCare Consumer Goods", "115", "150", 16),
    ("Herbal Shampoo 360 ml", "SEED-SHAMPOO", "Personal Care", "PakCare Consumer Goods", "420", "510", 10),
    ("Toothpaste 100 g", "SEED-TOOTHPASTE", "Personal Care", "PakCare Consumer Goods", "210", "265", 10),
    ("Laundry Detergent 1 Kg", "SEED-DETERGENT", "Household", "Ravi Home Essentials", "390", "465", 10),
    ("Dishwashing Liquid 500 ml", "SEED-DISHSOAP", "Household", "Ravi Home Essentials", "220", "285", 8),
    ("Floor Cleaner 1 Litre", "SEED-FLOOR-CLEANER", "Household", "Ravi Home Essentials", "310", "385", 8),
    ("Frozen Chicken Nuggets 500 g", "SEED-NUGGETS", "Frozen Foods", "Coastal Frozen Foods", "650", "790", 6),
    ("Frozen Paratha Pack", "SEED-PARATHA", "Frozen Foods", "Coastal Frozen Foods", "410", "495", 8),
    ("White Bread Large Loaf", "SEED-BREAD", "Bakery", "Fresh Supply Co.", "150", "190", 10),
    ("Rusk Toast 300 g", "SEED-RUSK", "Bakery", "Fresh Supply Co.", "185", "235", 8),
    ("Canned Sweet Corn 400 g", "SEED-CORN", "Household", "National Foods Distributor", "210", "275", 8),
)

PURCHASE_COUNT = 12
SALE_COUNT = 42
PURCHASE_LINES_PER_ORDER = 6
SALE_LINES_PER_ORDER = 5
PURCHASE_NOTES = (
    "SEED-PURCHASE-001",
    "SEED-PURCHASE-002",
) + tuple(
    f"SEED-PURCHASE-{order_number:03}"
    for order_number in range(3, PURCHASE_COUNT + 1)
)


def stock_quantity(product_index: int, reorder_level: int) -> int:
    if product_index in {0, 5, 12, 20, 33}:
        return max(0, reorder_level - 2)
    if product_index in {2, 10, 17, 26}:
        return reorder_level
    return 20 + (product_index * 7) % 65


def purchase_item_plan(
    order_index: int,
    product_ids: dict[str, int],
    product_costs: dict[str, Decimal],
) -> list[tuple[int, int, Decimal]]:
    start = order_index * 5
    items = []
    for line_index in range(PURCHASE_LINES_PER_ORDER):
        product = PRODUCTS[(start + line_index * 7) % len(PRODUCTS)]
        sku = product[1]
        items.append(
            (
                product_ids[sku],
                12 + (order_index * 3 + line_index * 5) % 30,
                product_costs[sku],
            )
        )
    return items


def sale_item_plan(
    sale_index: int,
    product_ids: dict[str, int],
    product_prices: dict[str, Decimal],
) -> list[tuple[int, int, Decimal]]:
    start = sale_index * 3
    items = []
    for line_index in range(SALE_LINES_PER_ORDER):
        product = PRODUCTS[(start + line_index * 7) % len(PRODUCTS)]
        sku = product[1]
        items.append(
            (
                product_ids[sku],
                1 + (sale_index + line_index) % 3,
                product_prices[sku],
            )
        )
    return items


def apply_inventory_delta(cursor, product_id: int, quantity_delta: int) -> None:
    if quantity_delta == 0:
        return

    cursor.execute(
        """
        UPDATE inventory
        SET quantity = quantity + %s,
            updated_at = NOW()
        WHERE product_id = %s
          AND quantity + %s >= 0
        RETURNING inventory_id
        """,
        (quantity_delta, product_id, quantity_delta),
    )
    if cursor.fetchone() is None:
        raise RuntimeError(
            f"Cannot apply seeded stock movement for product {product_id}"
        )


def run_if_seed_transaction_missing(
    cursor,
    lookup_sql: str,
    lookup_params: tuple,
    create_transaction: Callable[[], None],
    validate_existing: Callable[[dict], None],
) -> bool:
    cursor.execute(lookup_sql, lookup_params)
    existing = cursor.fetchone()
    if existing is not None:
        if cursor.fetchone() is not None:
            raise RuntimeError(
                "Multiple existing transactions match a sample key; "
                "refusing to skip an ambiguous match"
            )
        validate_existing(existing)
        return False

    create_transaction()
    return True


def assert_existing_transaction_consistent(
    transaction_kind: str,
    transaction_id: int,
    transaction_total: Decimal,
    expected_items: list[tuple[int, int, Decimal]],
    existing_items: list[dict],
) -> None:
    price_column = "unit_cost" if transaction_kind == "purchase" else "unit_price"

    expected_item_counts = Counter(expected_items)
    actual_item_counts = Counter(
        (
            item["product_id"],
            item["quantity"],
            Decimal(str(item[price_column])),
        )
        for item in existing_items
    )
    expected_total = sum(
        (quantity * price for _, quantity, price in expected_items),
        Decimal("0"),
    )
    actual_total = sum(
        (Decimal(str(item["line_total"])) for item in existing_items),
        Decimal("0"),
    )
    line_totals_match = all(
        Decimal(str(item["line_total"]))
        == item["quantity"] * Decimal(str(item[price_column]))
        for item in existing_items
    )

    if (
        actual_item_counts != expected_item_counts
        or not line_totals_match
        or actual_total != expected_total
        or Decimal(str(transaction_total)) != expected_total
    ):
        raise RuntimeError(
            f"Existing seeded {transaction_kind} {transaction_id} is "
            "incomplete or inconsistent; refusing to skip it"
        )


def validate_existing_transaction(
    cursor,
    transaction_kind: str,
    transaction_id: int,
    transaction_total: Decimal,
    expected_items: list[tuple[int, int, Decimal]],
) -> None:
    transaction_config = {
        "purchase": ("purchase_items", "purchase_id", "unit_cost"),
        "sale": ("sale_items", "sale_id", "unit_price"),
    }
    if transaction_kind not in transaction_config:
        raise ValueError(f"Unsupported seed transaction type: {transaction_kind}")

    items_table, foreign_key, price_column = transaction_config[transaction_kind]
    cursor.execute(
        f"""
        SELECT product_id, quantity, {price_column}, line_total
        FROM public.{items_table}
        WHERE {foreign_key} = %s
        """,
        (transaction_id,),
    )
    rows = cursor.fetchall()
    existing_items = [
        row
        if isinstance(row, Mapping)
        else {
            "product_id": row[0],
            "quantity": row[1],
            price_column: row[2],
            "line_total": row[3],
        }
        for row in rows
    ]
    assert_existing_transaction_consistent(
        transaction_kind,
        transaction_id,
        transaction_total,
        expected_items,
        existing_items,
    )


def verify_seed_batch_record(
    cursor,
    seed_batch_id: str,
    table_name: str,
    record_id: int,
) -> None:
    cursor.execute(
        """
        SELECT 1
        FROM public.seed_batch_records
        WHERE seed_batch_id=%s AND table_name=%s AND record_id=%s
        FOR KEY SHARE
        """,
        (seed_batch_id, table_name, record_id),
    )
    if cursor.fetchone() is None:
        raise RuntimeError(
            f"Existing seeded {table_name} record is not owned by this batch"
        )


def validate_existing_purchase(
    cursor,
    existing: Mapping,
    seed_batch_id: str,
    purchase_key: str,
    note: str,
    manager_id: int,
    supplier_id: int,
    purchase_date: datetime,
    expected_items: list[tuple[int, int, Decimal]],
) -> None:
    if (
        existing["idempotency_key"] != purchase_key
        or existing["notes"] != note
        or existing["created_by_user_id"] != manager_id
        or existing["supplier_id"] != supplier_id
        or existing["purchase_date"] != purchase_date
    ):
        raise RuntimeError(
            "Existing purchase does not match the expected seed identity "
            "(owner, supplier, purchase date, or note)"
        )

    purchase_id = existing["purchase_id"]
    verify_seed_batch_record(
        cursor,
        seed_batch_id,
        "purchases",
        purchase_id,
    )

    cursor.execute(
        "SELECT purchase_item_id FROM public.purchase_items "
        "WHERE purchase_id=%s ORDER BY purchase_item_id FOR UPDATE",
        (purchase_id,),
    )
    item_ids = [row[0] for row in cursor.fetchall()]
    if item_ids:
        cursor.execute(
            """
            SELECT record_id
            FROM public.seed_batch_records
            WHERE seed_batch_id=%s
              AND table_name='purchase_items'
              AND record_id=ANY(%s)
            FOR KEY SHARE
            """,
            (seed_batch_id, item_ids),
        )
        mapped_item_ids = {row[0] for row in cursor.fetchall()}
    else:
        mapped_item_ids = set()
    if mapped_item_ids != set(item_ids):
        raise RuntimeError(
            "Existing purchase items are not completely owned by this batch"
        )

    validate_existing_transaction(
        cursor,
        "purchase",
        purchase_id,
        existing["total_amount"],
        expected_items,
    )


def validate_existing_sale(
    cursor,
    existing: Mapping,
    seed_batch_id: str,
    sale_key: str,
    user_id: int,
    customer_id: int,
    payment_method: str,
    expected_items: list[tuple[int, int, Decimal]],
) -> None:
    if (
        existing["idempotency_key"] != sale_key
        or existing["user_id"] != user_id
        or existing["customer_id"] != customer_id
        or existing["payment_method"] != payment_method
    ):
        raise RuntimeError(
            "Existing sale does not match the expected seed identity "
            "(owner, customer, or payment method)"
        )

    sale_id = existing["sale_id"]
    verify_seed_batch_record(cursor, seed_batch_id, "sales", sale_id)

    cursor.execute(
        "SELECT sale_item_id FROM public.sale_items "
        "WHERE sale_id=%s ORDER BY sale_item_id FOR UPDATE",
        (sale_id,),
    )
    item_ids = [row[0] for row in cursor.fetchall()]
    if item_ids:
        cursor.execute(
            """
            SELECT record_id
            FROM public.seed_batch_records
            WHERE seed_batch_id=%s
              AND table_name='sale_items'
              AND record_id=ANY(%s)
            FOR KEY SHARE
            """,
            (seed_batch_id, item_ids),
        )
        mapped_item_ids = {row[0] for row in cursor.fetchall()}
    else:
        mapped_item_ids = set()
    if mapped_item_ids != set(item_ids):
        raise RuntimeError(
            "Existing sale items are not completely owned by this batch"
        )

    validate_existing_transaction(
        cursor,
        "sale",
        sale_id,
        existing["total_amount"],
        expected_items,
    )


def run_if_seed_sale_missing(
    cursor,
    seed_batch_id: str,
    sale_key: str,
    user_id: int,
    customer_id: int,
    payment_method: str,
    expected_items: list[tuple[int, int, Decimal]],
    create_sale: Callable[[], None],
) -> bool:
    def validate_sale(existing: Mapping) -> None:
        validate_existing_sale(
            cursor,
            existing,
            seed_batch_id,
            sale_key,
            user_id,
            customer_id,
            payment_method,
            expected_items,
        )

    return run_if_seed_transaction_missing(
        cursor,
        "SELECT sale_id, customer_id, user_id, payment_method, total_amount, "
        "idempotency_key FROM public.sales "
        "WHERE idempotency_key=%s ORDER BY sale_id FOR UPDATE",
        (sale_key,),
        create_sale,
        validate_sale,
    )


def normalize_category_name(name: str) -> str:
    return name.strip().casefold()


def resolve_seed_categories(cursor, track: Callable[[str, int], None]) -> dict[str, int]:
    desired_names = {
        normalize_category_name(name): name
        for name in CATEGORIES
    }
    matching_ids: dict[str, list[int]] = {
        normalized_name: [] for normalized_name in desired_names
    }

    cursor.execute("SELECT category_id, name FROM categories")
    for row in cursor.fetchall():
        normalized_name = normalize_category_name(row["name"])
        if normalized_name in matching_ids:
            matching_ids[normalized_name].append(row["category_id"])

    category_ids = {}
    for normalized_name, name in desired_names.items():
        existing_ids = matching_ids[normalized_name]
        if len(existing_ids) > 1:
            raise RuntimeError(
                f"Multiple existing categories match {name!r} "
                "after normalization; refusing ambiguous mapping"
            )
        if existing_ids:
            category_ids[name] = existing_ids[0]
            continue

        cursor.execute(
            "INSERT INTO categories(name) VALUES (%s) RETURNING category_id",
            (name,),
        )
        category_id = cursor.fetchone()["category_id"]
        track("categories", category_id)
        category_ids[name] = category_id

    return category_ids


def insert_purchase_item(
    cursor,
    purchase_id: int,
    product_id: int,
    quantity: int,
    unit_cost: Decimal,
) -> int:
    cursor.execute(
        """
        INSERT INTO purchase_items
            (purchase_id, product_id, quantity, unit_cost)
        VALUES (%s, %s, %s, %s)
        RETURNING purchase_item_id
        """,
        (purchase_id, product_id, quantity, unit_cost),
    )
    purchase_item_id = cursor.fetchone()["purchase_item_id"]
    apply_inventory_delta(cursor, product_id, quantity)
    return purchase_item_id


def insert_sale_item(
    cursor,
    sale_id: int,
    product_id: int,
    quantity: int,
    unit_price: Decimal,
) -> int:
    cursor.execute(
        """
        INSERT INTO sale_items
            (sale_id, product_id, quantity, unit_price)
        VALUES (%s, %s, %s, %s)
        RETURNING sale_item_id
        """,
        (sale_id, product_id, quantity, unit_price),
    )
    sale_item_id = cursor.fetchone()["sale_item_id"]
    apply_inventory_delta(cursor, product_id, -quantity)
    return sale_item_id


def planned_counts() -> dict[str, int]:
    return {
        "categories": len(CATEGORIES),
        "suppliers": len(SUPPLIERS),
        "customers": len(CUSTOMERS),
        "users": 3,
        "products": len(PRODUCTS),
        "inventory": len(PRODUCTS),
        "purchases": PURCHASE_COUNT,
        "purchase_items": PURCHASE_COUNT * PURCHASE_LINES_PER_ORDER,
        "sales": SALE_COUNT,
        "sale_items": SALE_COUNT * SALE_LINES_PER_ORDER,
    }


def sample_purchase_date(
    batch_created_at: datetime,
    order_index: int,
) -> datetime:
    return batch_created_at - timedelta(
        days=4 + order_index * 4,
        hours=order_index % 9,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the local target and report the plan without connecting",
    )
    args = parser.parse_args()

    environment = os.getenv("ENVIRONMENT", "").strip().lower()
    test_url = os.getenv("TEST_DATABASE_URL", "").strip()
    allow_write = os.getenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "").strip() == "1"
    approved_database_id = os.getenv("SMART_INVENTORY_APPROVED_TEST_DB_ID", "").strip()
    seed_batch_id = os.getenv("SEED_BATCH_ID", "").strip()

    if not test_url:
        refuse("TEST_DATABASE_URL is not configured")
    if environment not in {"development", "test", "dev"}:
        refuse("ENVIRONMENT must explicitly be development or test")
    if not allow_write:
        refuse("SMART_INVENTORY_ALLOW_TEST_DB_WRITE=1 is required")
    if approved_database_id != "smart_inventory_dev":
        refuse("SMART_INVENTORY_APPROVED_TEST_DB_ID must be smart_inventory_dev")
    if seed_batch_id != EXPECTED_SEED_BATCH_ID:
        refuse(
            "SEED_BATCH_ID must be "
            f"{EXPECTED_SEED_BATCH_ID}"
        )
    if "neon.tech" in test_url.lower():
        refuse("Neon targets are not allowed for this test seed")

    try:
        validate_local_test_url(test_url)
        parsed_url = urlparse(test_url)
        if parsed_url.hostname != "127.0.0.1" or parsed_url.port != 5432:
            refuse("TEST_DATABASE_URL must target 127.0.0.1:5432 exactly")
    except ValueError as exc:
        refuse(str(exc))

    demo_passwords = {
        "demo_admin": os.getenv("SEED_DEMO_ADMIN_PASSWORD", ""),
        "demo_manager": os.getenv("SEED_DEMO_MANAGER_PASSWORD", ""),
        "demo_cashier": os.getenv("SEED_DEMO_CASHIER_PASSWORD", ""),
    }
    if not args.dry_run and any(
        len(password) < 12 for password in demo_passwords.values()
    ):
        refuse("SEED_DEMO_* test passwords must each be at least 12 characters")
    if (
        not args.dry_run
        and len(set(demo_passwords.values())) != len(demo_passwords)
    ):
        refuse("SEED_DEMO_* test passwords must be distinct")

    if args.dry_run:
        print("Dry run only; no database connection was opened.")
        print(
            "Maximum inserts for an empty database: "
            + " ".join(
                f"{table}={count}"
                for table, count in planned_counts().items()
            )
        )
        print(
            "Existing matching categories, suppliers, customers, products, "
            "and demo users are reused without updating them."
        )
        print(
            "Existing inventory quantities are starting stock; only newly "
            "created transaction lines adjust stock, and matching transactions "
            "are skipped."
        )
        return

    try:
        conn = psycopg2.connect(
            test_url,
            host=EXPECTED_HOST,
            hostaddr=EXPECTED_HOST,
            port=EXPECTED_PORT,
            dbname=EXPECTED_DATABASE,
            connect_timeout=10,
        )
    except Exception as exc:
        refuse(f"could not connect to the isolated test target ({type(exc).__name__})")

    try:
        with conn.cursor() as cur:
            verify_connected_target(cur)

        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT
                        to_regclass('public.seed_batches') IS NOT NULL
                            AS seed_batches_exists,
                        to_regclass('public.seed_batch_records') IS NOT NULL
                            AS seed_records_exists
                    """
                )
                seed_schema = cur.fetchone()
                if (
                    not seed_schema["seed_batches_exists"]
                    or not seed_schema["seed_records_exists"]
                ):
                    refuse("migration 003_seed_batches.sql is required")

                cur.execute(
                    "INSERT INTO seed_batches(seed_batch_id, database_identity) "
                    "VALUES (%s, %s) "
                    "ON CONFLICT(seed_batch_id) DO NOTHING",
                    (seed_batch_id, approved_database_id),
                )
                cur.execute(
                    "SELECT database_identity, created_at FROM seed_batches "
                    "WHERE seed_batch_id=%s FOR UPDATE",
                    (seed_batch_id,),
                )
                batch = cur.fetchone()
                if batch is None or batch["database_identity"] != approved_database_id:
                    refuse("seed batch belongs to a different database")
                batch_created_at = batch["created_at"]

                def track(table_name: str, record_id: int) -> None:
                    cur.execute(
                        "INSERT INTO seed_batch_records "
                        "(seed_batch_id, table_name, record_id) "
                        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (seed_batch_id, table_name, record_id),
                    )

                pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
                demo_users = {
                    "demo_admin": ("admin", demo_passwords["demo_admin"]),
                    "demo_manager": ("manager", demo_passwords["demo_manager"]),
                    "demo_cashier": ("cashier", demo_passwords["demo_cashier"]),
                }
                demo_user_ids = {}
                for username, (role, password) in demo_users.items():
                    cur.execute(
                        "SELECT user_id, role FROM users WHERE username=%s",
                        (username,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        cur.execute(
                            """
                            INSERT INTO users(username, password_hash, role)
                            VALUES (%s, %s, %s) RETURNING user_id
                            """,
                            (username, pwd_context.hash(password), role),
                        )
                        row = cur.fetchone()
                        track("users", row["user_id"])
                    elif row["role"] != role:
                        refuse(f"existing {username} account has an unexpected role")
                    demo_user_ids[username] = row["user_id"]

                category_ids = resolve_seed_categories(cur, track)

                supplier_ids = {}
                for name, phone, address in SUPPLIERS:
                    cur.execute(
                        "SELECT supplier_id FROM suppliers "
                        "WHERE name=%s ORDER BY supplier_id LIMIT 1",
                        (name,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        cur.execute(
                            "INSERT INTO suppliers(name, phone, address) "
                            "VALUES (%s, %s, %s) RETURNING supplier_id",
                            (name, phone, address),
                        )
                        row = cur.fetchone()
                        track("suppliers", row["supplier_id"])
                    supplier_ids[name] = row["supplier_id"]

                customer_ids = []
                for name, phone in CUSTOMERS:
                    cur.execute(
                        "SELECT customer_id FROM customers "
                        "WHERE name=%s AND phone=%s ORDER BY customer_id LIMIT 1",
                        (name, phone),
                    )
                    row = cur.fetchone()
                    if row is None:
                        cur.execute(
                            "INSERT INTO customers(name, phone) "
                            "VALUES (%s, %s) RETURNING customer_id",
                            (name, phone),
                        )
                        row = cur.fetchone()
                        track("customers", row["customer_id"])
                    customer_ids.append(row["customer_id"])

                product_ids = {}
                product_costs = {}
                product_prices = {}
                product_reorder = {}
                for (
                    name,
                    sku,
                    category,
                    supplier,
                    cost,
                    sale,
                    reorder,
                ) in PRODUCTS:
                    cur.execute(
                        """
                        SELECT product_id, cost_price, sale_price, reorder_level
                        FROM products WHERE sku=%s
                        """,
                        (sku,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        cur.execute(
                            """
                            INSERT INTO products
                                (name, sku, category_id, supplier_id, cost_price,
                                 sale_price, reorder_level, active)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
                            RETURNING product_id, cost_price, sale_price, reorder_level
                            """,
                            (
                                name,
                                sku,
                                category_ids[category],
                                supplier_ids[supplier],
                                Decimal(cost),
                                Decimal(sale),
                                reorder,
                            ),
                        )
                        row = cur.fetchone()
                        track("products", row["product_id"])
                    product_ids[sku] = row["product_id"]
                    product_costs[sku] = Decimal(str(row["cost_price"]))
                    product_prices[sku] = Decimal(str(row["sale_price"]))
                    product_reorder[sku] = row["reorder_level"]

                for product_index, product in enumerate(PRODUCTS):
                    sku = product[1]
                    cur.execute(
                        """
                        INSERT INTO inventory(product_id, quantity)
                        VALUES (%s, %s)
                        ON CONFLICT(product_id) DO NOTHING
                        RETURNING inventory_id
                        """,
                        (
                            product_ids[sku],
                            stock_quantity(
                                product_index,
                                product_reorder[sku],
                            ),
                        ),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        track("inventory", row["inventory_id"])

                manager_id = demo_user_ids["demo_manager"]
                cashier_id = demo_user_ids["demo_cashier"]
                for order_index in range(PURCHASE_COUNT):
                    order_key = f"smart-inventory-sample-v2-purchase-{order_index + 1:03}"
                    note = PURCHASE_NOTES[order_index]
                    supplier_id = supplier_ids[
                        SUPPLIERS[order_index % len(SUPPLIERS)][0]
                    ]
                    purchase_date = sample_purchase_date(
                        batch_created_at,
                        order_index,
                    )
                    expected_items = purchase_item_plan(
                        order_index,
                        product_ids,
                        product_costs,
                    )
                    expected_total = sum(
                        (
                            quantity * unit_cost
                            for _, quantity, unit_cost in expected_items
                        ),
                        Decimal("0"),
                    )

                    def create_purchase() -> None:
                        cur.execute(
                            """
                            INSERT INTO purchases
                                (supplier_id, created_by_user_id, purchase_date,
                                 notes, total_amount, idempotency_key)
                            VALUES (%s, %s, %s, %s, 0, %s)
                            RETURNING purchase_id
                            """,
                            (
                                supplier_id,
                                manager_id,
                                purchase_date,
                                note,
                                order_key,
                            ),
                        )
                        purchase_id = cur.fetchone()["purchase_id"]
                        track("purchases", purchase_id)
                        for product_id, quantity, cost in expected_items:
                            purchase_item_id = insert_purchase_item(
                                cur,
                                purchase_id,
                                product_id,
                                quantity,
                                cost,
                            )
                            track("purchase_items", purchase_item_id)
                        cur.execute(
                            "UPDATE purchases SET total_amount=%s WHERE purchase_id=%s",
                            (expected_total, purchase_id),
                        )

                    def validate_purchase(existing: dict) -> None:
                        validate_existing_purchase(
                            cur,
                            existing,
                            seed_batch_id,
                            order_key,
                            note,
                            manager_id,
                            supplier_id,
                            purchase_date,
                            expected_items,
                        )

                    run_if_seed_transaction_missing(
                        cur,
                        "SELECT purchase_id, supplier_id, purchase_date, "
                        "total_amount, notes, created_by_user_id, "
                        "idempotency_key FROM public.purchases "
                        "WHERE notes=%s OR idempotency_key=%s "
                        "ORDER BY purchase_id FOR UPDATE",
                        (note, order_key),
                        create_purchase,
                        validate_purchase,
                    )

                for sale_index in range(SALE_COUNT):
                    sale_key = f"smart-inventory-sample-v2-sale-{sale_index + 1:03}"
                    user_id = cashier_id if sale_index % 3 else demo_user_ids["demo_manager"]
                    customer_id = customer_ids[(sale_index * 7) % len(customer_ids)]
                    payment_method = (
                        "Cash",
                        "Card",
                        "Bank Transfer",
                    )[sale_index % 3]
                    expected_items = sale_item_plan(
                        sale_index,
                        product_ids,
                        product_prices,
                    )
                    expected_total = sum(
                        (
                            quantity * unit_price
                            for _, quantity, unit_price in expected_items
                        ),
                        Decimal("0"),
                    )

                    def create_sale() -> None:
                        day_offset = sale_index * 37 // SALE_COUNT
                        hour_offset = (sale_index * 5) % 12
                        cur.execute(
                            """
                            INSERT INTO sales
                                (customer_id, user_id, sale_date, payment_method,
                                 total_amount, idempotency_key)
                            VALUES (
                                %s, %s,
                                NOW() - (%s * INTERVAL '1 day')
                                    - (%s * INTERVAL '1 hour'),
                                %s, 0, %s
                            )
                            RETURNING sale_id
                            """,
                            (
                                customer_id,
                                user_id,
                                day_offset,
                                hour_offset,
                                payment_method,
                                sale_key,
                            ),
                        )
                        sale_id = cur.fetchone()["sale_id"]
                        track("sales", sale_id)
                        for product_id, quantity, price in expected_items:
                            sale_item_id = insert_sale_item(
                                cur,
                                sale_id,
                                product_id,
                                quantity,
                                price,
                            )
                            track("sale_items", sale_item_id)
                        cur.execute(
                            "UPDATE sales SET total_amount=%s WHERE sale_id=%s",
                            (expected_total, sale_id),
                        )

                    run_if_seed_sale_missing(
                        cur,
                        seed_batch_id,
                        sale_key,
                        user_id,
                        customer_id,
                        payment_method,
                        expected_items,
                        create_sale,
                    )

        print("Development seed completed in the explicitly approved local database.")
    except Exception as exc:
        print(f"Seed failed: {type(exc).__name__}", file=sys.stderr)
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
