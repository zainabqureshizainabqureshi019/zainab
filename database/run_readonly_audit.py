"""Read-only audit for the local Smart Inventory development database."""

import json
import os
import re
import sys

import psycopg2


TARGET_HOST = "127.0.0.1"
TARGET_PORT = 5432
TARGET_DATABASE = "smart_inventory_dev"
PLANNED_BATCH_ID = "pakistani-supermarket-sample-v2"

APPLICATION_TABLES = (
    "categories",
    "customers",
    "inventory",
    "products",
    "purchase_items",
    "purchases",
    "sale_items",
    "sales",
    "suppliers",
    "users",
)
TRACKING_TABLES = ("seed_batches", "seed_batch_records")
EXPECTED_TABLES = APPLICATION_TABLES + TRACKING_TABLES

PURCHASE_KEYS = tuple(
    f"smart-inventory-sample-v2-purchase-{number:03}"
    for number in range(1, 13)
)
PURCHASE_NOTES = tuple(
    f"SEED-PURCHASE-{number:03}"
    for number in range(1, 13)
)
SALE_KEYS = tuple(
    f"smart-inventory-sample-v2-sale-{number:03}"
    for number in range(1, 43)
)


def emit(label: str, value: object) -> None:
    print(f"{label}={json.dumps(value, sort_keys=True, default=str)}")


def safe_error_message(error: psycopg2.Error, password: str) -> str:
    message = " ".join(str(error).split())
    if password:
        message = message.replace(password, "[REDACTED]")
    message = re.sub(
        r"(?i)postgres(?:ql)?://\S+",
        "[REDACTED_CONNECTION_URL]",
        message,
    )
    message = re.sub(
        r"(?i)\bpassword\s*[:=]\s*\S+",
        "password=[REDACTED]",
        message,
    )
    message = re.sub(
        r'(?i)\buser\s+(?:"[^"]+"|\S+)',
        "user [REDACTED]",
        message,
    )
    return message[:300]


def run_audit() -> int:
    try:
        password = os.environ["PGPASSWORD"]
    except KeyError:
        print("CONNECTION=FAIL; PGPASSWORD is missing from this process.")
        return 2

    conn = None
    try:
        conn = psycopg2.connect(
            host=TARGET_HOST,
            port=TARGET_PORT,
            dbname=TARGET_DATABASE,
            user="postgres",
            password=password,
            connect_timeout=7,
            application_name="smart_inventory_readonly_audit",
            options=(
                "-c default_transaction_read_only=on "
                "-c statement_timeout=20000"
            ),
        )
        conn.set_session(readonly=True, autocommit=False)

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT current_database(),
                       inet_server_addr()::text,
                       inet_server_port(),
                       current_setting('server_version'),
                       current_setting('transaction_read_only')
                """
            )
            database, address, port, version, read_only = cursor.fetchone()
            identity = {
                "database": database,
                "server_address": address,
                "server_port": port,
                "server_version": version,
                "transaction_read_only": read_only,
            }
            target_verified = (
                database == TARGET_DATABASE
                and address.split("/")[0] == TARGET_HOST
                and port == TARGET_PORT
                and read_only == "on"
            )
            emit("DATABASE_IDENTITY", identity)
            print(f"TARGET_VERIFIED={'PASS' if target_verified else 'FAIL'}")
            if not target_verified:
                return 1

            cursor.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """
            )
            actual_tables = {row[0] for row in cursor.fetchall()}
            missing_tables = [
                table for table in EXPECTED_TABLES
                if table not in actual_tables
            ]
            unexpected_tables = sorted(actual_tables - set(EXPECTED_TABLES))
            emit(
                "TABLES",
                {
                    "expected_count": len(EXPECTED_TABLES),
                    "actual_public_base_table_count": len(actual_tables),
                    "missing_expected": missing_tables,
                    "additional_tables": unexpected_tables,
                },
            )

            row_counts = {}
            for table in EXPECTED_TABLES:
                if table not in actual_tables:
                    row_counts[table] = None
                    continue
                cursor.execute(f'SELECT COUNT(*) FROM public."{table}"')
                row_counts[table] = cursor.fetchone()[0]
            emit("TABLE_ROW_COUNTS", row_counts)

            tracking_ready = all(
                table in actual_tables for table in TRACKING_TABLES
            )
            if tracking_ready:
                cursor.execute(
                    """
                    SELECT batch.seed_batch_id,
                           batch.database_identity,
                           batch.created_at,
                           COUNT(record.record_id) AS total_records
                    FROM public.seed_batches AS batch
                    LEFT JOIN public.seed_batch_records AS record
                      ON record.seed_batch_id = batch.seed_batch_id
                    GROUP BY batch.seed_batch_id,
                             batch.database_identity,
                             batch.created_at
                    ORDER BY batch.created_at, batch.seed_batch_id
                    """
                )
                batches = [
                    {
                        "seed_batch_id": row[0],
                        "database_identity": row[1],
                        "created_at": row[2],
                        "total_records": row[3],
                    }
                    for row in cursor.fetchall()
                ]

                cursor.execute(
                    """
                    SELECT seed_batch_id, table_name, COUNT(*)
                    FROM public.seed_batch_records
                    GROUP BY seed_batch_id, table_name
                    ORDER BY seed_batch_id, table_name
                    """
                )
                batch_record_counts = [
                    {
                        "seed_batch_id": row[0],
                        "table_name": row[1],
                        "record_count": row[2],
                    }
                    for row in cursor.fetchall()
                ]
                planned_batch = next(
                    (
                        batch for batch in batches
                        if batch["seed_batch_id"] == PLANNED_BATCH_ID
                    ),
                    None,
                )
                emit("SEED_BATCH_HISTORY", batches)
                emit("SEED_BATCH_RECORD_COUNTS", batch_record_counts)
                emit("PLANNED_BATCH_HISTORY", planned_batch)
            else:
                print(
                    "SEED_BATCH_HISTORY=UNAVAILABLE; "
                    "one or both tracking tables are missing."
                )

            if {"purchases", "sales"} <= actual_tables:
                cursor.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'purchases'
                    """
                )
                purchase_columns = {
                    row[0] for row in cursor.fetchall()
                }
                cursor.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'sales'
                    """
                )
                sale_columns = {row[0] for row in cursor.fetchall()}

                key_columns_ready = (
                    {"purchase_id", "idempotency_key", "notes"}
                    <= purchase_columns
                    and {"sale_id", "idempotency_key"} <= sale_columns
                )
                if key_columns_ready:
                    cursor.execute(
                        """
                        SELECT purchase_id, idempotency_key, notes
                        FROM public.purchases
                        WHERE idempotency_key = ANY(%s)
                           OR notes = ANY(%s)
                        ORDER BY purchase_id
                        """,
                        (list(PURCHASE_KEYS), list(PURCHASE_NOTES)),
                    )
                    purchase_matches = [
                        {
                            "purchase_id": row[0],
                            "idempotency_key": row[1],
                            "notes": row[2],
                        }
                        for row in cursor.fetchall()
                    ]
                    cursor.execute(
                        """
                        SELECT sale_id, idempotency_key
                        FROM public.sales
                        WHERE idempotency_key = ANY(%s)
                        ORDER BY sale_id
                        """,
                        (list(SALE_KEYS),),
                    )
                    sale_matches = [
                        {
                            "sale_id": row[0],
                            "idempotency_key": row[1],
                        }
                        for row in cursor.fetchall()
                    ]
                    emit(
                        "PLANNED_PURCHASE_KEY_OR_NOTE_MATCHES",
                        purchase_matches,
                    )
                    emit("PLANNED_SALE_KEY_MATCHES", sale_matches)
                else:
                    print(
                        "PLANNED_KEY_CHECKS=UNAVAILABLE; "
                        "required transaction columns are missing."
                    )
            else:
                print(
                    "PLANNED_KEY_CHECKS=UNAVAILABLE; "
                    "purchases or sales table is missing."
                )

            reconciliation_tables = {
                "products",
                "inventory",
                "purchase_items",
                "sale_items",
            }
            if reconciliation_tables <= actual_tables:
                cursor.execute(
                    """
                    WITH purchased AS (
                        SELECT product_id, SUM(quantity)::bigint AS quantity
                        FROM public.purchase_items
                        GROUP BY product_id
                    ),
                    sold AS (
                        SELECT product_id, SUM(quantity)::bigint AS quantity
                        FROM public.sale_items
                        GROUP BY product_id
                    )
                    SELECT product.product_id,
                           product.sku,
                           inventory.quantity,
                           COALESCE(purchased.quantity, 0),
                           COALESCE(sold.quantity, 0),
                           inventory.quantity
                             - COALESCE(purchased.quantity, 0)
                             + COALESCE(sold.quantity, 0)
                    FROM public.products AS product
                    LEFT JOIN public.inventory AS inventory
                      ON inventory.product_id = product.product_id
                    LEFT JOIN purchased
                      ON purchased.product_id = product.product_id
                    LEFT JOIN sold
                      ON sold.product_id = product.product_id
                    WHERE purchased.product_id IS NOT NULL
                       OR sold.product_id IS NOT NULL
                    ORDER BY product.product_id
                    """
                )
                movement_rows = cursor.fetchall()
                product_diagnostics = [
                    {
                        "product_id": row[0],
                        "sku": row[1],
                        "current_quantity": row[2],
                        "purchased_quantity": row[3],
                        "sold_quantity": row[4],
                        "implied_opening_quantity": row[5],
                    }
                    for row in movement_rows
                ]
                emit(
                    "INVENTORY_RECONCILIATION",
                    {
                        "products_with_transactions": len(movement_rows),
                        "missing_inventory_skus": [
                            row[1] for row in movement_rows
                            if row[2] is None
                        ],
                        "negative_inventory_skus": [
                            row[1] for row in movement_rows
                            if row[2] is not None and row[2] < 0
                        ],
                        "negative_implied_opening_skus": [
                            row[1] for row in movement_rows
                            if row[5] is not None and row[5] < 0
                        ],
                        "note": (
                            "Implied opening stock is diagnostic only; "
                            "no opening-balance ledger is represented here."
                        ),
                    },
                )
                emit("INVENTORY_PRODUCT_DETAILS", product_diagnostics)
            else:
                print(
                    "INVENTORY_RECONCILIATION=UNAVAILABLE; "
                    "one or more required tables are missing."
                )

            total_tables = {
                "purchases",
                "purchase_items",
                "sales",
                "sale_items",
            }
            if total_tables <= actual_tables:
                cursor.execute(
                    """
                    SELECT
                      (
                        SELECT COUNT(*)
                        FROM public.purchases AS purchase
                        WHERE purchase.total_amount <> COALESCE(
                            (
                                SELECT SUM(item.quantity * item.unit_cost)
                                FROM public.purchase_items AS item
                                WHERE item.purchase_id = purchase.purchase_id
                            ),
                            0
                        )
                      ),
                      (
                        SELECT COUNT(*)
                        FROM public.sales AS sale
                        WHERE sale.total_amount <> COALESCE(
                            (
                                SELECT SUM(item.quantity * item.unit_price)
                                FROM public.sale_items AS item
                                WHERE item.sale_id = sale.sale_id
                            ),
                            0
                        )
                      )
                    """
                )
                purchase_mismatches, sale_mismatches = cursor.fetchone()
                emit(
                    "TRANSACTION_TOTAL_CHECKS",
                    {
                        "purchase_total_mismatches": purchase_mismatches,
                        "sale_total_mismatches": sale_mismatches,
                    },
                )
            else:
                print(
                    "TRANSACTION_TOTAL_CHECKS=UNAVAILABLE; "
                    "one or more required tables are missing."
                )

        conn.rollback()
        print("READ_ONLY_TRANSACTION=PASS; transaction rolled back.")
        return 0
    except psycopg2.Error as exc:
        sqlstate = exc.pgcode
        print(
            "AUDIT=FAIL; "
            f"database_error={type(exc).__name__}; "
            f"sqlstate={sqlstate or 'unavailable'}; "
            f"safe_diagnostic={safe_error_message(exc, password)}"
        )
        return 1
    finally:
        if conn is not None:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    sys.exit(run_audit())
