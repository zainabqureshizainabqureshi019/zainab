"""Canonical request hashing and migration compatibility helpers."""

import hashlib
import json
from collections import Counter
from decimal import Decimal

from fastapi import HTTPException


def canonical_decimal(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def hash_request(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def ensure_checkout_migration(cursor) -> None:
    cursor.execute(
        """
        SELECT
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'sales'
                  AND column_name = 'idempotency_key'
            ) AS sales_key,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'sales'
                  AND column_name = 'request_hash'
            ) AS sales_hash,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'purchases'
                  AND column_name = 'idempotency_key'
            ) AS purchases_key,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'purchases'
                  AND column_name = 'request_hash'
            ) AS purchases_hash,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'purchases'
                  AND column_name = 'created_by_user_id'
            ) AS purchases_creator,
            EXISTS (
                SELECT 1 FROM pg_indexes
                WHERE indexname = 'uq_sales_user_idempotency'
                  AND tablename = 'sales'
            ) AS sales_index,
            EXISTS (
                SELECT 1 FROM pg_indexes
                WHERE indexname = 'uq_purchases_user_idempotency'
                  AND tablename = 'purchases'
            ) AS purchases_index
        """
    )
    status = cursor.fetchone()
    required = (
        status["sales_key"]
        and status["sales_hash"]
        and status["purchases_key"]
        and status["purchases_hash"]
        and status["purchases_creator"]
        and status["sales_index"]
        and status["purchases_index"]
    )
    if not required:
        raise HTTPException(
            status_code=503,
            detail=(
                "Checkout idempotency migration 002 is required. "
                "Apply database/migrations/002_checkout_idempotency.sql "
                "to an approved development database before retrying."
            ),
        )


def is_missing_migration_error(exc: Exception) -> bool:
    pgcode = getattr(exc, "pgcode", None)
    return pgcode in {"42703", "42P01"}


def validate_replay_items(
    *,
    transaction_kind: str,
    transaction_id: int,
    header_total,
    existing_items: list[dict],
    expected_items: list[tuple[int, int, Decimal] | tuple[int, int]],
) -> None:
    if transaction_kind == "purchase":
        actual_counts = Counter(
            (
                int(item["product_id"]),
                int(item["quantity"]),
                Decimal(str(item["unit_cost"])),
            )
            for item in existing_items
        )
        expected_counts = Counter(
            (product_id, quantity, unit_cost)
            for product_id, quantity, unit_cost in expected_items
        )
        price_field = "unit_cost"
    elif transaction_kind == "sale":
        actual_counts = Counter(
            (
                int(item["product_id"]),
                int(item["quantity"]),
            )
            for item in existing_items
        )
        expected_counts = Counter(expected_items)
        price_field = "unit_price"
    else:
        raise ValueError("Unsupported replay transaction type")

    line_totals_match = all(
        Decimal(str(item["line_total"]))
        == int(item["quantity"]) * Decimal(str(item[price_field]))
        for item in existing_items
    )
    actual_total = sum(
        (Decimal(str(item["line_total"])) for item in existing_items),
        Decimal("0"),
    )
    if (
        actual_counts != expected_counts
        or not line_totals_match
        or actual_total != Decimal(str(header_total))
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Existing {transaction_kind} replay is incomplete or inconsistent"
            ),
        )
