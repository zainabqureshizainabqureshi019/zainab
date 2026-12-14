"""Rollback only exact records owned by the approved development seed batch."""

import os
import sys
from datetime import datetime
from decimal import Decimal

import psycopg2

if __package__:
    from . import seed_development
    from .database_safety import (
        EXPECTED_DATABASE,
        EXPECTED_HOST,
        EXPECTED_PORT,
        EXPECTED_SEED_BATCH_ID,
        is_loopback_address,
        validate_local_test_url,
    )
else:
    import seed_development
    from database_safety import (
        EXPECTED_DATABASE,
        EXPECTED_HOST,
        EXPECTED_PORT,
        EXPECTED_SEED_BATCH_ID,
        is_loopback_address,
        validate_local_test_url,
    )


TABLE_KEYS = {
    "sale_items": "sale_item_id",
    "purchase_items": "purchase_item_id",
    "sales": "sale_id",
    "purchases": "purchase_id",
    "inventory": "inventory_id",
    "products": "product_id",
    "customers": "customer_id",
    "suppliers": "supplier_id",
    "categories": "category_id",
    "users": "user_id",
}
DELETE_ORDER = tuple(TABLE_KEYS)
DEMO_USERS = {
    "demo_admin": "admin",
    "demo_manager": "manager",
    "demo_cashier": "cashier",
}


def refuse(message: str) -> None:
    print(f"Refusing rollback: {message}", file=sys.stderr)
    raise SystemExit(2)


def validate_configuration(
    test_url: str,
    environment: str,
    write_approved: bool,
    rollback_approved: bool,
    approved_database_id: str,
    seed_batch_id: str,
) -> None:
    if not test_url or environment not in {"development", "test", "dev"}:
        refuse("require TEST_DATABASE_URL and development/test ENVIRONMENT")
    if not write_approved:
        refuse("SMART_INVENTORY_ALLOW_TEST_DB_WRITE=1 is required")
    if not rollback_approved:
        refuse("SMART_INVENTORY_ALLOW_SEED_ROLLBACK=1 is required")
    if approved_database_id != EXPECTED_DATABASE:
        refuse("approved database identity must be smart_inventory_dev")
    if seed_batch_id != EXPECTED_SEED_BATCH_ID:
        refuse("SEED_BATCH_ID does not match the approved development seed")
    if "neon.tech" in test_url.lower():
        refuse("Neon targets are disallowed")
    try:
        validate_local_test_url(test_url)
    except ValueError as exc:
        refuse(str(exc))


def reject_external_references(
    cursor,
    source_table: str,
    source_alias: str,
    source_id: str,
    foreign_key: str,
    target_ids: list[int],
    owner_table: str,
    seed_batch_id: str,
) -> None:
    if not target_ids:
        return
    cursor.execute(
        f"""
        SELECT COUNT(*)
        FROM public.{source_table} {source_alias}
        WHERE {source_alias}.{foreign_key} = ANY(%s)
          AND NOT EXISTS (
              SELECT 1
              FROM public.seed_batch_records br
              WHERE br.seed_batch_id=%s
                AND br.table_name=%s
                AND br.record_id={source_alias}.{source_id}
          )
        """,
        (target_ids, seed_batch_id, owner_table),
    )
    if cursor.fetchone()[0]:
        raise RuntimeError(
            f"Seed {owner_table} records are referenced by "
            "records outside this batch"
        )


def lock_tracked_rows(
    cursor,
    seed_batch_id: str,
    records: dict[str, list[int]],
) -> None:
    cursor.execute(
        """
        SELECT table_name, record_id
        FROM public.seed_batch_records
        WHERE seed_batch_id=%s
        ORDER BY table_name, record_id
        FOR UPDATE
        """,
        (seed_batch_id,),
    )
    locked_mappings = {
        (table_name, record_id)
        for table_name, record_id in cursor.fetchall()
    }
    expected_mappings = {
        (table_name, record_id)
        for table_name, record_ids in records.items()
        for record_id in record_ids
    }
    if locked_mappings != expected_mappings:
        raise RuntimeError("Seed batch mappings changed during rollback")

    for table_name in sorted(TABLE_KEYS):
        primary_key = TABLE_KEYS[table_name]
        record_ids = sorted(records[table_name])
        if not record_ids:
            continue
        cursor.execute(
            f"""
            SELECT {primary_key}
            FROM public.{table_name}
            WHERE {primary_key} = ANY(%s)
            ORDER BY {primary_key}
            FOR UPDATE
            """,
            (record_ids,),
        )
        locked_ids = [row[0] for row in cursor.fetchall()]
        if locked_ids != record_ids:
            raise RuntimeError(
                f"Tracked {table_name} records changed during rollback"
            )


def verify_demo_user_password_hashes(
    cursor,
    records: dict[str, list[int]],
    recorded_hashes: dict[int, str] | None,
) -> None:
    user_ids = records["users"]
    if not user_ids:
        return
    if recorded_hashes is None or set(recorded_hashes) != set(user_ids):
        raise RuntimeError(
            "Cannot safely roll back demo users without recorded "
            "password-hash ownership metadata"
        )

    cursor.execute(
        "SELECT user_id, password_hash FROM public.users "
        "WHERE user_id = ANY(%s)",
        (user_ids,),
    )
    current_hashes = {
        user_id: password_hash
        for user_id, password_hash in cursor.fetchall()
    }
    if current_hashes != recorded_hashes:
        raise RuntimeError(
            "A tracked demo-user password hash changed; refusing rollback"
        )


def _require_batch_timestamp(actual, batch_created_at, table_name: str) -> None:
    if actual != batch_created_at:
        raise RuntimeError(
            f"Tracked {table_name} record does not match the batch creation "
            "timestamp; ownership is ambiguous"
        )


def verify_tracked_entity_ownership(
    cursor,
    records: dict[str, list[int]],
    batch_created_at,
) -> None:
    cursor.execute(
        """
        SELECT user_id, username, role, created_at
        FROM public.users
        WHERE user_id = ANY(%s)
        """,
        (records["users"],),
    )
    for user_id, username, role, created_at in cursor.fetchall():
        if DEMO_USERS.get(username) != role:
            raise RuntimeError("Tracked user is not an expected seed demo user")
        _require_batch_timestamp(created_at, batch_created_at, "user")

    desired_categories = {
        seed_development.normalize_category_name(name)
        for name in seed_development.CATEGORIES
    }
    cursor.execute(
        """
        SELECT category_id, name, created_at
        FROM public.categories
        WHERE category_id = ANY(%s)
        """,
        (records["categories"],),
    )
    seen_category_names = set()
    for category_id, name, created_at in cursor.fetchall():
        normalized_name = seed_development.normalize_category_name(name)
        if normalized_name not in desired_categories:
            raise RuntimeError("Tracked category is not part of the seed data")
        if normalized_name in seen_category_names:
            raise RuntimeError("Tracked categories have ambiguous normalized names")
        seen_category_names.add(normalized_name)
        _require_batch_timestamp(created_at, batch_created_at, "category")

    expected_suppliers = {
        (name, phone, address)
        for name, phone, address in seed_development.SUPPLIERS
    }
    cursor.execute(
        """
        SELECT supplier_id, name, phone, address, created_at
        FROM public.suppliers
        WHERE supplier_id = ANY(%s)
        """,
        (records["suppliers"],),
    )
    for _, name, phone, address, created_at in cursor.fetchall():
        if (name, phone, address) not in expected_suppliers:
            raise RuntimeError("Tracked supplier does not match seed data")
        _require_batch_timestamp(created_at, batch_created_at, "supplier")

    expected_customers = set(seed_development.CUSTOMERS)
    cursor.execute(
        """
        SELECT customer_id, name, phone, created_at
        FROM public.customers
        WHERE customer_id = ANY(%s)
        """,
        (records["customers"],),
    )
    for _, name, phone, created_at in cursor.fetchall():
        if (name, phone) not in expected_customers:
            raise RuntimeError("Tracked customer does not match seed data")
        _require_batch_timestamp(created_at, batch_created_at, "customer")

    cursor.execute(
        """
        SELECT p.product_id, p.name, p.sku, c.name, s.name,
               p.cost_price, p.sale_price, p.reorder_level, p.active,
               p.created_at
        FROM public.products p
        LEFT JOIN public.categories c ON c.category_id = p.category_id
        LEFT JOIN public.suppliers s ON s.supplier_id = p.supplier_id
        WHERE p.product_id = ANY(%s)
        """,
        (records["products"],),
    )
    expected_products = {
        product[1]: product for product in seed_development.PRODUCTS
    }
    for (
        _,
        name,
        sku,
        category_name,
        supplier_name,
        cost_price,
        sale_price,
        reorder_level,
        active,
        created_at,
    ) in cursor.fetchall():
        expected = expected_products.get(sku)
        if expected is None:
            raise RuntimeError("Tracked product SKU is not part of the seed data")
        if (
            name != expected[0]
            or seed_development.normalize_category_name(category_name or "")
            != seed_development.normalize_category_name(expected[2])
            or supplier_name != expected[3]
            or Decimal(str(cost_price)) != Decimal(expected[4])
            or Decimal(str(sale_price)) != Decimal(expected[5])
            or reorder_level != expected[6]
            or active is not True
        ):
            raise RuntimeError("Tracked product does not match seed data")
        _require_batch_timestamp(created_at, batch_created_at, "product")


def verify_tracked_inventory(
    cursor,
    records: dict[str, list[int]],
    batch_created_at,
) -> set[int]:
    cursor.execute(
        """
        SELECT i.inventory_id, i.product_id, i.quantity, i.updated_at,
               p.sku, p.reorder_level
        FROM public.inventory i
        JOIN public.products p ON p.product_id = i.product_id
        WHERE i.inventory_id = ANY(%s)
        """,
        (records["inventory"],),
    )
    inventory_rows = cursor.fetchall()
    if {row[0] for row in inventory_rows} != set(records["inventory"]):
        raise RuntimeError("Tracked inventory rows are missing or ambiguous")
    if not inventory_rows:
        return set()

    owned_product_ids = set(records["products"])
    starting_quantities = {}
    product_ids = set()
    product_indexes = {
        product[1]: (index, product[6])
        for index, product in enumerate(seed_development.PRODUCTS)
    }
    for _, product_id, quantity, updated_at, sku, reorder_level in inventory_rows:
        if product_id not in owned_product_ids:
            raise RuntimeError(
                "Cannot establish the original quantity for inventory "
                "attached to a pre-existing product"
            )
        if sku not in product_indexes:
            raise RuntimeError("Tracked inventory references a non-seed product")
        product_index, expected_reorder_level = product_indexes[sku]
        if reorder_level != expected_reorder_level:
            raise RuntimeError(
                "Tracked product reorder level changed; inventory ownership "
                "is ambiguous"
            )
        if quantity < 0:
            raise RuntimeError("Tracked inventory has an invalid negative quantity")
        _require_batch_timestamp(updated_at, batch_created_at, "inventory")
        product_ids.add(product_id)
        starting_quantities[product_id] = seed_development.stock_quantity(
            product_index,
            reorder_level,
        )

    expected_quantities = dict(starting_quantities)
    cursor.execute(
        "SELECT product_id, quantity FROM public.purchase_items "
        "WHERE purchase_id = ANY(%s)",
        (records["purchases"],),
    )
    for product_id, quantity in cursor.fetchall():
        if product_id not in expected_quantities:
            raise RuntimeError(
                "Tracked purchase moved stock for inventory not owned by "
                "this batch"
            )
        expected_quantities[product_id] += quantity

    cursor.execute(
        "SELECT product_id, quantity FROM public.sale_items "
        "WHERE sale_id = ANY(%s)",
        (records["sales"],),
    )
    for product_id, quantity in cursor.fetchall():
        if product_id not in expected_quantities:
            raise RuntimeError(
                "Tracked sale moved stock for inventory not owned by "
                "this batch"
            )
        expected_quantities[product_id] -= quantity

    for _, product_id, quantity, _, _, _ in inventory_rows:
        if quantity != expected_quantities[product_id]:
            raise RuntimeError(
                "Tracked inventory quantity changed after seeding; "
                "refusing rollback"
            )
    return product_ids


def verify_transaction_inventory_ownership(
    cursor,
    records: dict[str, list[int]],
    owned_inventory_product_ids: set[int],
) -> None:
    if not records["purchases"] and not records["sales"]:
        return

    cursor.execute(
        """
        SELECT product_id
        FROM public.purchase_items
        WHERE purchase_id = ANY(%s)
        UNION
        SELECT product_id
        FROM public.sale_items
        WHERE sale_id = ANY(%s)
        """,
        (records["purchases"], records["sales"]),
    )
    moved_product_ids = {row[0] for row in cursor.fetchall()}
    if not moved_product_ids.issubset(owned_inventory_product_ids):
        raise RuntimeError(
            "Cannot safely roll back transactions that changed "
            "pre-existing inventory"
        )


def verify_tracked_transactions(
    cursor,
    records: dict[str, list[int]],
    batch_created_at: datetime,
) -> None:
    if not records["purchases"] and not records["sales"]:
        return

    cursor.execute(
        """
        SELECT product_id, sku, cost_price, sale_price
        FROM public.products
        WHERE sku = ANY(%s)
        """,
        ([product[1] for product in seed_development.PRODUCTS],),
    )
    product_rows = cursor.fetchall()
    product_ids = {row[1]: row[0] for row in product_rows}
    product_costs = {
        row[1]: Decimal(str(row[2])) for row in product_rows
    }
    product_prices = {
        row[1]: Decimal(str(row[3])) for row in product_rows
    }
    expected_skus = {product[1] for product in seed_development.PRODUCTS}
    if set(product_ids) != expected_skus:
        raise RuntimeError("Sample products are missing; transaction ownership is ambiguous")

    cursor.execute(
        "SELECT user_id, username, role FROM public.users "
        "WHERE username = ANY(%s)",
        (list(DEMO_USERS),),
    )
    demo_users = {
        row[1]: (row[0], row[2]) for row in cursor.fetchall()
    }
    if any(
        username not in demo_users or demo_users[username][1] != role
        for username, role in DEMO_USERS.items()
    ):
        raise RuntimeError("Expected demo-user identities are missing or changed")

    manager_id = demo_users["demo_manager"][0]
    cashier_id = demo_users["demo_cashier"][0]

    supplier_names = [supplier[0] for supplier in seed_development.SUPPLIERS]
    cursor.execute(
        "SELECT supplier_id, name FROM public.suppliers "
        "WHERE name = ANY(%s) ORDER BY supplier_id",
        (supplier_names,),
    )
    supplier_ids = {}
    for supplier_id, supplier_name in cursor.fetchall():
        supplier_ids.setdefault(supplier_name, supplier_id)
    if set(supplier_ids) != set(supplier_names):
        raise RuntimeError("Expected purchase suppliers are missing")

    cursor.execute(
        """
        SELECT purchase_id, supplier_id, purchase_date, idempotency_key,
               notes, created_by_user_id, total_amount
        FROM public.purchases
        WHERE purchase_id = ANY(%s)
        """,
        (records["purchases"],),
    )
    purchase_rows = cursor.fetchall()
    expected_purchase_keys = {
        f"smart-inventory-sample-v2-purchase-{index + 1:03}": index
        for index in range(seed_development.PURCHASE_COUNT)
    }
    expected_purchase_notes = {
        note: index
        for index, note in enumerate(seed_development.PURCHASE_NOTES)
    }
    for (
        purchase_id,
        supplier_id,
        purchase_date,
        key,
        note,
        created_by,
        total,
    ) in purchase_rows:
        index = expected_purchase_notes.get(note)
        expected_supplier_id = (
            supplier_ids[
                seed_development.SUPPLIERS[
                    index % len(seed_development.SUPPLIERS)
                ][0]
            ]
            if index is not None
            else None
        )
        if (
            index is None
            or expected_purchase_keys.get(key) != index
            or created_by != manager_id
            or supplier_id != expected_supplier_id
            or purchase_date != seed_development.sample_purchase_date(
                batch_created_at,
                index,
            )
        ):
            raise RuntimeError(
                "Tracked purchase does not match its expected seed identity"
            )
        expected_items = seed_development.purchase_item_plan(
            index,
            product_ids,
            product_costs,
        )
        seed_development.validate_existing_transaction(
            cursor,
            "purchase",
            purchase_id,
            total,
            expected_items,
        )

    cursor.execute(
        """
        SELECT sale_id, idempotency_key, user_id, total_amount
        FROM public.sales
        WHERE sale_id = ANY(%s)
        """,
        (records["sales"],),
    )
    sale_rows = cursor.fetchall()
    expected_sale_keys = {
        f"smart-inventory-sample-v2-sale-{index + 1:03}": index
        for index in range(seed_development.SALE_COUNT)
    }
    for sale_id, key, user_id, total in sale_rows:
        index = expected_sale_keys.get(key)
        if index is None:
            raise RuntimeError("Tracked sale does not match seed transaction keys")
        expected_user_id = (
            cashier_id if index % 3 else manager_id
        )
        if user_id != expected_user_id:
            raise RuntimeError("Tracked sale user does not match seed data")
        expected_items = seed_development.sale_item_plan(
            index,
            product_ids,
            product_prices,
        )
        seed_development.validate_existing_transaction(
            cursor,
            "sale",
            sale_id,
            total,
            expected_items,
        )


def verify_tracked_item_parents(
    cursor,
    records: dict[str, list[int]],
) -> None:
    for table_name, primary_key, parent_table, parent_key in (
        ("purchase_items", "purchase_item_id", "purchases", "purchase_id"),
        ("sale_items", "sale_item_id", "sales", "sale_id"),
    ):
        parent_ids = records[parent_table]
        if not parent_ids:
            if records[table_name]:
                raise RuntimeError(
                    f"Tracked {table_name} records have no tracked parent"
                )
            continue
        cursor.execute(
            f"SELECT {primary_key}, {parent_key} "
            f"FROM public.{table_name} "
            f"WHERE {parent_key} = ANY(%s) "
            f"ORDER BY {primary_key}",
            (parent_ids,),
        )
        item_rows = cursor.fetchall()
        if {row[0] for row in item_rows} != set(records[table_name]):
            raise RuntimeError(
                f"Tracked {table_name} mappings are incomplete"
            )
        owned_parent_ids = set(records[parent_table])
        if any(
            row[1] not in owned_parent_ids
            for row in item_rows
        ):
            raise RuntimeError(
                f"Tracked {table_name} record belongs to a transaction "
                "outside this batch"
            )


def verify_and_delete_batch(
    cursor,
    seed_batch_id: str,
    records: dict[str, list[int]],
    batch_created_at,
    recorded_user_hashes: dict[int, str] | None,
) -> None:
    lock_tracked_rows(cursor, seed_batch_id, records)
    verify_demo_user_password_hashes(
        cursor,
        records,
        recorded_user_hashes,
    )
    verify_tracked_entity_ownership(cursor, records, batch_created_at)
    verify_tracked_transactions(cursor, records, batch_created_at)
    verify_tracked_item_parents(cursor, records)
    owned_inventory_product_ids = verify_tracked_inventory(
        cursor,
        records,
        batch_created_at,
    )
    verify_transaction_inventory_ownership(
        cursor,
        records,
        owned_inventory_product_ids,
    )

    reject_external_references(
        cursor,
        "products",
        "p",
        "product_id",
        "category_id",
        records["categories"],
        "products",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "products",
        "p",
        "product_id",
        "supplier_id",
        records["suppliers"],
        "products",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "purchases",
        "p",
        "purchase_id",
        "supplier_id",
        records["suppliers"],
        "purchases",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "sales",
        "s",
        "sale_id",
        "customer_id",
        records["customers"],
        "sales",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "sales",
        "s",
        "sale_id",
        "user_id",
        records["users"],
        "sales",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "purchases",
        "p",
        "purchase_id",
        "created_by_user_id",
        records["users"],
        "purchases",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "sale_items",
        "si",
        "sale_item_id",
        "product_id",
        records["products"],
        "sale_items",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "purchase_items",
        "pi",
        "purchase_item_id",
        "product_id",
        records["products"],
        "purchase_items",
        seed_batch_id,
    )
    reject_external_references(
        cursor,
        "inventory",
        "i",
        "inventory_id",
        "product_id",
        records["products"],
        "inventory",
        seed_batch_id,
    )

    for table_name in DELETE_ORDER:
        primary_key = TABLE_KEYS[table_name]
        record_ids = records[table_name]
        if record_ids:
            cursor.execute(
                f"DELETE FROM public.{table_name} "
                f"WHERE {primary_key} = ANY(%s)",
                (record_ids,),
            )
    cursor.execute(
        "DELETE FROM public.seed_batches WHERE seed_batch_id=%s",
        (seed_batch_id,),
    )


def main() -> int:
    test_url = os.getenv("TEST_DATABASE_URL", "").strip()
    environment = os.getenv("ENVIRONMENT", "").strip().lower()
    write_approved = (
        os.getenv("SMART_INVENTORY_ALLOW_TEST_DB_WRITE", "").strip() == "1"
    )
    rollback_approved = (
        os.getenv("SMART_INVENTORY_ALLOW_SEED_ROLLBACK", "").strip() == "1"
    )
    approved_database_id = (
        os.getenv("SMART_INVENTORY_APPROVED_TEST_DB_ID", "").strip()
    )
    seed_batch_id = os.getenv("SEED_BATCH_ID", "").strip()
    validate_configuration(
        test_url,
        environment,
        write_approved,
        rollback_approved,
        approved_database_id,
        seed_batch_id,
    )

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
        refuse(
            "could not connect to the approved local database "
            f"({type(exc).__name__})"
        )
    try:
        with conn:
            with conn.cursor() as cursor:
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
                    raise RuntimeError(
                        "Connected database identity does not match "
                        "the approved local target"
                    )

                cursor.execute(
                    """
                    SELECT database_identity, created_at
                    FROM public.seed_batches
                    WHERE seed_batch_id=%s
                    FOR UPDATE
                    """,
                    (seed_batch_id,),
                )
                batch = cursor.fetchone()
                if batch is None or batch[0] != EXPECTED_DATABASE:
                    raise RuntimeError(
                        "Expected seed batch ownership could not be verified"
                    )
                batch_created_at = batch[1]

                cursor.execute(
                    "SELECT DISTINCT table_name "
                    "FROM public.seed_batch_records "
                    "WHERE seed_batch_id=%s",
                    (seed_batch_id,),
                )
                unknown_tables = {
                    row[0] for row in cursor.fetchall()
                } - TABLE_KEYS.keys()
                if unknown_tables:
                    raise RuntimeError(
                        "Seed batch contains an unsupported table mapping"
                    )

                records = {}
                for table_name in TABLE_KEYS:
                    cursor.execute(
                        "SELECT record_id FROM public.seed_batch_records "
                        "WHERE seed_batch_id=%s AND table_name=%s",
                        (seed_batch_id, table_name),
                    )
                    records[table_name] = [
                        row[0] for row in cursor.fetchall()
                    ]

                verify_and_delete_batch(
                    cursor,
                    seed_batch_id,
                    records,
                    batch_created_at,
                    recorded_user_hashes=None,
                )
        print("Seed rollback completed for the approved batch.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
