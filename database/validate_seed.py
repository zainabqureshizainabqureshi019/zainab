"""Read-only validation of records owned by the approved development seed."""

import os
import sys

import psycopg2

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


TABLE_KEYS = {
    "categories": "category_id",
    "suppliers": "supplier_id",
    "customers": "customer_id",
    "users": "user_id",
    "products": "product_id",
    "inventory": "inventory_id",
    "purchases": "purchase_id",
    "purchase_items": "purchase_item_id",
    "sales": "sale_id",
    "sale_items": "sale_item_id",
}


def refuse(message: str) -> None:
    print(f"Refusing validation: {message}", file=sys.stderr)
    raise SystemExit(2)


def validate_configuration(
    test_url: str,
    environment: str,
    allow_write: bool,
    approved_database_id: str,
    seed_batch_id: str,
) -> None:
    if not test_url or environment not in {"development", "test", "dev"} or not allow_write:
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
    if approved_database_id != EXPECTED_DATABASE:
        refuse("approved database identity must be smart_inventory_dev")
    if seed_batch_id != EXPECTED_SEED_BATCH_ID:
        refuse("SEED_BATCH_ID does not match the approved development seed")


def open_read_only_connection(test_url: str):
    try:
        conn = psycopg2.connect(
            test_url,
            host=EXPECTED_HOST,
            hostaddr=EXPECTED_HOST,
            port=EXPECTED_PORT,
            dbname=EXPECTED_DATABASE,
            connect_timeout=10,
            options=(
                "-c default_transaction_read_only=on "
                "-c statement_timeout=20000"
            ),
        )
    except Exception as exc:
        refuse(
            "could not connect to the approved local database "
            f"({type(exc).__name__})"
        )
    try:
        conn.set_session(readonly=True, autocommit=False)
    except Exception as exc:
        conn.close()
        refuse(f"could not enable read-only mode ({type(exc).__name__})")
    return conn


def verify_connection_target(cursor) -> None:
    cursor.execute(
        """
        SELECT current_database(),
               inet_server_addr()::text,
               inet_server_port(),
               current_setting('transaction_read_only')
        """
    )
    database, address, port, read_only = cursor.fetchone()
    if (
        database != EXPECTED_DATABASE
        or not is_loopback_address(address)
        or port != EXPECTED_PORT
        or read_only != "on"
    ):
        refuse("connected database identity or read-only mode did not match target")


def validate_connected_seed(
    cursor,
    approved_database_id: str,
    seed_batch_id: str,
) -> tuple[dict[str, int], dict[str, int]]:
    cursor.execute(
        "SELECT database_identity FROM public.seed_batches "
        "WHERE seed_batch_id=%s",
        (seed_batch_id,),
    )
    batch = cursor.fetchone()
    if batch is None or batch[0] != approved_database_id:
        refuse("seed batch ownership mismatch")

    counts = {}
    missing_records = 0
    for table_name, primary_key in TABLE_KEYS.items():
        cursor.execute(
            "SELECT record_id FROM public.seed_batch_records "
            "WHERE seed_batch_id=%s AND table_name=%s",
            (seed_batch_id, table_name),
        )
        record_ids = [row[0] for row in cursor.fetchall()]
        counts[table_name] = len(record_ids)
        if not record_ids:
            continue
        cursor.execute(
            f"SELECT COUNT(*) FROM public.{table_name} "
            f"WHERE {primary_key} = ANY(%s)",
            (record_ids,),
        )
        missing_records += len(record_ids) - cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM public.sale_items si
        JOIN public.seed_batch_records br
          ON br.seed_batch_id=%s
         AND br.table_name='sale_items'
         AND br.record_id=si.sale_item_id
        WHERE si.line_total != si.quantity * si.unit_price
        """,
        (seed_batch_id,),
    )
    inconsistent_sale_items = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM public.purchase_items pi
        JOIN public.seed_batch_records br
          ON br.seed_batch_id=%s
         AND br.table_name='purchase_items'
         AND br.record_id=pi.purchase_item_id
        WHERE pi.line_total != pi.quantity * pi.unit_cost
        """,
        (seed_batch_id,),
    )
    inconsistent_purchase_items = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM public.sales s
        JOIN public.seed_batch_records br
          ON br.seed_batch_id=%s
         AND br.table_name='sales'
         AND br.record_id=s.sale_id
        WHERE s.total_amount != (
            SELECT COALESCE(SUM(si.line_total), 0)
            FROM public.sale_items si
            WHERE si.sale_id=s.sale_id
        )
        """,
        (seed_batch_id,),
    )
    inconsistent_sale_totals = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM public.purchases p
        JOIN public.seed_batch_records br
          ON br.seed_batch_id=%s
         AND br.table_name='purchases'
         AND br.record_id=p.purchase_id
        WHERE p.total_amount != (
            SELECT COALESCE(SUM(pi.line_total), 0)
            FROM public.purchase_items pi
            WHERE pi.purchase_id=p.purchase_id
        )
        """,
        (seed_batch_id,),
    )
    inconsistent_purchase_totals = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM public.inventory i
        JOIN public.seed_batch_records br
          ON br.seed_batch_id=%s
         AND br.table_name='inventory'
         AND br.record_id=i.inventory_id
        WHERE i.quantity < 0
        """,
        (seed_batch_id,),
    )
    inconsistent_inventory = cursor.fetchone()[0]

    cursor.execute(
        "SELECT COUNT(*) FROM public.seed_batch_records "
        "WHERE seed_batch_id=%s AND table_name NOT IN "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (seed_batch_id, *TABLE_KEYS),
    )
    unsupported_mappings = cursor.fetchone()[0]

    checks = {
        "missing_records": missing_records,
        "inconsistent_sale_items": inconsistent_sale_items,
        "inconsistent_purchase_items": inconsistent_purchase_items,
        "inconsistent_sale_totals": inconsistent_sale_totals,
        "inconsistent_purchase_totals": inconsistent_purchase_totals,
        "inconsistent_inventory": inconsistent_inventory,
        "unsupported_mappings": unsupported_mappings,
    }
    return counts, checks


def main() -> int:
    test_url = os.getenv("TEST_DATABASE_URL", "").strip()
    environment = os.getenv("ENVIRONMENT", "").strip().lower()
    allow_write = (
        os.getenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "").strip() == "1"
    )
    approved_database_id = (
        os.getenv("SMART_INVENTORY_APPROVED_TEST_DB_ID", "").strip()
    )
    seed_batch_id = os.getenv("SEED_BATCH_ID", "").strip()
    validate_configuration(
        test_url,
        environment,
        allow_write,
        approved_database_id,
        seed_batch_id,
    )

    conn = open_read_only_connection(test_url)
    try:
        with conn.cursor() as cursor:
            verify_connection_target(cursor)
            counts, checks = validate_connected_seed(
                cursor,
                approved_database_id,
                seed_batch_id,
            )

        print(
            " ".join(f"{name}={count}" for name, count in counts.items())
            + " "
            + " ".join(f"{name}={count}" for name, count in checks.items())
        )
        if any(checks.values()):
            return 1
        return 0
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
