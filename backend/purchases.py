
"""Purchase Management APIs for Smart Inventory."""

from decimal import Decimal
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg2.extras import RealDictCursor

from backend.database import get_connection
from backend.auth import require_roles
from backend.pagination import Pagination, get_pagination
from backend.idempotency import (
    canonical_decimal,
    ensure_checkout_migration,
    hash_request,
    validate_replay_items,
)
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


router = APIRouter(prefix="/purchases", tags=["Purchases"])


# Admin and Manager permissions
ManagerOrAdmin = Depends(require_roles("admin", "manager"))


class PurchaseCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    supplier_id: int | None = Field(default=None, gt=0)
    notes: str | None = None


class PurchaseItemCreate(BaseModel):
    purchase_id: int = Field(..., gt=0)
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)
    unit_cost: float = Field(..., ge=0)


class PurchaseCheckoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int = Field(..., gt=0, strict=True)
    quantity: int = Field(..., gt=0, strict=True)
    unit_cost: Decimal = Field(..., ge=0)


class PurchaseCheckoutRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    supplier_id: int | None = Field(default=None, gt=0, strict=True)
    notes: str | None = None
    items: list[PurchaseCheckoutItem] = Field(..., min_length=1)

    @model_validator(mode="after")
    def aggregate_duplicate_items(self):
        quantities: dict[int, int] = {}
        costs: dict[int, Decimal] = {}
        for item in self.items:
            if item.product_id in costs and costs[item.product_id] != item.unit_cost:
                raise ValueError(
                    "Duplicate products must use the same unit cost"
                )
            costs[item.product_id] = item.unit_cost
            quantities[item.product_id] = (
                quantities.get(item.product_id, 0) + item.quantity
            )
            if quantities[item.product_id] > 2147483647:
                raise ValueError(
                    "Aggregated quantity exceeds PostgreSQL INTEGER limits"
                )
        self.items = [
            PurchaseCheckoutItem(
                product_id=product_id,
                quantity=quantity,
                unit_cost=costs[product_id],
            )
            for product_id, quantity in sorted(quantities.items())
        ]
        return self


@router.get("/")
def get_purchases(
    pagination: Pagination = Depends(get_pagination),
    current_user: dict = ManagerOrAdmin,
):
    """Get all purchases. Admin and Manager only."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                SELECT
                    p.purchase_id,
                    p.supplier_id,
                    s.name AS supplier_name,
                    p.purchase_date,
                    p.total_amount,
                    p.notes
                FROM purchases p
                LEFT JOIN suppliers s
                    ON p.supplier_id = s.supplier_id
                ORDER BY p.purchase_id DESC
                LIMIT %s OFFSET %s
            """, (pagination.page_size, pagination.offset))

            return [dict(row) for row in cursor.fetchall()]


@router.post("/checkout", status_code=201)
def checkout_purchase(
    data: PurchaseCheckoutRequest,
    current_user: dict = ManagerOrAdmin,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Create a complete purchase and increase stock atomically."""

    if not isinstance(idempotency_key, str):
        idempotency_key = None
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key:
            raise HTTPException(status_code=400, detail="Idempotency-Key is required")
        if len(idempotency_key) > 128:
            raise HTTPException(
                status_code=400,
                detail="Idempotency-Key must be 128 characters or fewer",
            )

    ordered_items: dict[int, dict] = {}
    for item in data.items:
        if item.product_id in ordered_items:
            if ordered_items[item.product_id]["unit_cost"] != item.unit_cost:
                raise HTTPException(
                    status_code=400,
                    detail="Duplicate products must use the same unit cost",
                )
            ordered_items[item.product_id]["quantity"] += item.quantity
            if ordered_items[item.product_id]["quantity"] > 2147483647:
                raise HTTPException(
                    status_code=400,
                    detail="Aggregated quantity exceeds PostgreSQL INTEGER limits",
                )
        else:
            ordered_items[item.product_id] = {
                "quantity": item.quantity,
                "unit_cost": item.unit_cost,
            }

    ordered_ids = sorted(ordered_items)
    request_hash = hash_request({
        "supplier_id": data.supplier_id,
        "notes": data.notes,
        "items": [
            {
                "product_id": product_id,
                "quantity": ordered_items[product_id]["quantity"],
                "unit_cost": canonical_decimal(
                    ordered_items[product_id]["unit_cost"]
                ),
            }
            for product_id in ordered_ids
        ],
    })
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if idempotency_key is not None:
                ensure_checkout_migration(cursor)
            if idempotency_key is not None:
                cursor.execute(
                    """
                    SELECT purchase_id, supplier_id, purchase_date,
                           notes, total_amount, request_hash
                    FROM purchases
                    WHERE idempotency_key = %s
                      AND created_by_user_id = %s
                    FOR SHARE
                    """,
                    (idempotency_key, current_user["user_id"]),
                )
                existing_purchase = cursor.fetchone()
                if existing_purchase is not None:
                    existing_purchase = dict(existing_purchase)
                    if existing_purchase["request_hash"] != request_hash:
                        raise HTTPException(
                            status_code=409,
                            detail="Idempotency-Key was already used with a different request",
                        )
                    cursor.execute(
                        """
                        SELECT purchase_item_id, product_id, quantity,
                               unit_cost, line_total
                        FROM purchase_items
                        WHERE purchase_id = %s
                        ORDER BY purchase_item_id
                        FOR SHARE
                        """,
                        (existing_purchase["purchase_id"],),
                    )
                    existing_items = [dict(row) for row in cursor.fetchall()]
                    expected_items = [
                        (
                            product_id,
                            ordered_items[product_id]["quantity"],
                            Decimal(str(ordered_items[product_id]["unit_cost"])),
                        )
                        for product_id in ordered_ids
                    ]
                    validate_replay_items(
                        transaction_kind="purchase",
                        transaction_id=int(existing_purchase["purchase_id"]),
                        header_total=existing_purchase["total_amount"],
                        existing_items=existing_items,
                        expected_items=expected_items,
                    )
                    conn.commit()
                    replay = {
                        "purchase": existing_purchase,
                        "items": [
                            {
                                "purchase_item_id": int(item["purchase_item_id"]),
                                "product_id": int(item["product_id"]),
                                "quantity": int(item["quantity"]),
                                "unit_cost": Decimal(str(item["unit_cost"])),
                                "line_total": Decimal(str(item["line_total"])),
                            }
                            for item in existing_items
                        ],
                        "total_amount": Decimal(str(existing_purchase["total_amount"])),
                    }
                    return JSONResponse(
                        status_code=200,
                        content=jsonable_encoder(replay),
                    )

            if data.supplier_id is not None:
                cursor.execute(
                    "SELECT supplier_id FROM suppliers "
                    "WHERE supplier_id = %s",
                    (data.supplier_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Supplier not found")

            cursor.execute(
                "SELECT product_id FROM products "
                "WHERE product_id = ANY(%s) "
                "ORDER BY product_id FOR UPDATE",
                (ordered_ids,),
            )
            found = {row["product_id"] for row in cursor.fetchall()}
            missing = [product_id for product_id in ordered_ids if product_id not in found]
            if missing:
                raise HTTPException(status_code=404, detail="One or more products were not found")

            if idempotency_key is None:
                cursor.execute(
                    """
                    INSERT INTO purchases (supplier_id, purchase_date, notes, total_amount)
                    VALUES (%s, NOW(), %s, 0)
                    RETURNING purchase_id, supplier_id, purchase_date, notes, total_amount
                    """,
                    (data.supplier_id, data.notes),
                )
                purchase = dict(cursor.fetchone())
            else:
                cursor.execute(
                    """
                    INSERT INTO purchases
                        (supplier_id, purchase_date, notes, total_amount,
                         created_by_user_id, idempotency_key, request_hash)
                    VALUES (%s, NOW(), %s, 0, %s, %s, %s)
                    ON CONFLICT (created_by_user_id, idempotency_key)
                    WHERE idempotency_key IS NOT NULL
                    DO NOTHING
                    RETURNING purchase_id, supplier_id, purchase_date, notes, total_amount
                    """,
                    (
                        data.supplier_id,
                        data.notes,
                        current_user["user_id"],
                        idempotency_key,
                        request_hash,
                    ),
                )
                inserted_purchase = cursor.fetchone()
                conflict_detected = inserted_purchase is None
                if conflict_detected:
                    cursor.execute(
                        """
                        SELECT purchase_id, supplier_id, purchase_date,
                               notes, total_amount, request_hash
                        FROM purchases
                        WHERE idempotency_key = %s
                          AND created_by_user_id = %s
                        FOR SHARE
                        """,
                        (idempotency_key, current_user["user_id"]),
                    )
                    inserted_purchase = cursor.fetchone()
                purchase = dict(inserted_purchase)
                if conflict_detected:
                    if purchase["request_hash"] != request_hash:
                        raise HTTPException(
                            status_code=409,
                            detail="Idempotency-Key was already used with a different request",
                        )
                    cursor.execute(
                        """
                        SELECT purchase_item_id, product_id, quantity,
                               unit_cost, line_total
                        FROM purchase_items
                        WHERE purchase_id = %s
                        ORDER BY purchase_item_id
                        FOR SHARE
                        """,
                        (purchase["purchase_id"],),
                    )
                    replay_items = [dict(row) for row in cursor.fetchall()]
                    expected_items = [
                        (
                            product_id,
                            ordered_items[product_id]["quantity"],
                            Decimal(str(ordered_items[product_id]["unit_cost"])),
                        )
                        for product_id in ordered_ids
                    ]
                    validate_replay_items(
                        transaction_kind="purchase",
                        transaction_id=int(purchase["purchase_id"]),
                        header_total=purchase["total_amount"],
                        existing_items=replay_items,
                        expected_items=expected_items,
                    )
                    conn.commit()
                    replay = {
                        "purchase": purchase,
                        "items": [
                            {
                                "purchase_item_id": int(item["purchase_item_id"]),
                                "product_id": int(item["product_id"]),
                                "quantity": int(item["quantity"]),
                                "unit_cost": Decimal(str(item["unit_cost"])),
                                "line_total": Decimal(str(item["line_total"])),
                            }
                            for item in replay_items
                        ],
                        "total_amount": Decimal(str(purchase["total_amount"])),
                    }
                    return JSONResponse(
                        status_code=200,
                        content=jsonable_encoder(replay),
                    )
            purchase_id = int(purchase["purchase_id"])

            total = Decimal("0")
            response_items = []
            for product_id in ordered_ids:
                quantity = ordered_items[product_id]["quantity"]
                unit_cost = Decimal(str(ordered_items[product_id]["unit_cost"]))
                cursor.execute(
                    """
                    INSERT INTO purchase_items
                        (purchase_id, product_id, quantity, unit_cost)
                    VALUES (%s, %s, %s, %s)
                    RETURNING purchase_item_id, purchase_id, product_id,
                              quantity, unit_cost, line_total
                    """,
                    (purchase_id, product_id, quantity, unit_cost),
                )
                item = dict(cursor.fetchone())

                cursor.execute(
                    """
                    INSERT INTO inventory (product_id, quantity)
                    VALUES (%s, %s)
                    ON CONFLICT (product_id)
                    DO UPDATE SET
                        quantity = inventory.quantity + EXCLUDED.quantity,
                        updated_at = NOW()
                    """,
                    (product_id, quantity),
                )

                line_total = Decimal(str(item["line_total"]))
                total += line_total
                response_items.append({
                    "purchase_item_id": int(item["purchase_item_id"]),
                    "product_id": int(item["product_id"]),
                    "quantity": int(item["quantity"]),
                    "unit_cost": Decimal(str(item["unit_cost"])),
                    "line_total": line_total,
                })

            cursor.execute(
                """
                UPDATE purchases
                SET total_amount = %s
                WHERE purchase_id = %s
                RETURNING purchase_id, supplier_id, purchase_date,
                          notes, total_amount
                """,
                (total, purchase_id),
            )
            purchase = dict(cursor.fetchone())
        conn.commit()

    return {
        "purchase": purchase,
        "items": response_items,
        "total_amount": Decimal(str(purchase["total_amount"])),
    }


@router.get("/{purchase_id}")
def get_purchase_by_id(
    purchase_id: int,
    current_user: dict = ManagerOrAdmin
):
    """Get one purchase with its items. Admin and Manager only."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:

            cursor.execute("""
                SELECT
                    p.purchase_id,
                    p.supplier_id,
                    s.name AS supplier_name,
                    p.purchase_date,
                    p.total_amount,
                    p.notes
                FROM purchases p
                LEFT JOIN suppliers s
                    ON p.supplier_id = s.supplier_id
                WHERE p.purchase_id = %s
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if purchase is None:
                raise HTTPException(
                    status_code=404,
                    detail="Purchase not found"
                )

            cursor.execute("""
                SELECT
                    pi.purchase_item_id,
                    pi.purchase_id,
                    pi.product_id,
                    pr.name AS product_name,
                    pi.quantity,
                    pi.unit_cost,
                    pi.line_total
                FROM purchase_items pi
                JOIN products pr
                    ON pi.product_id = pr.product_id
                WHERE pi.purchase_id = %s
                ORDER BY pi.purchase_item_id
            """, (purchase_id,))

            items = [dict(row) for row in cursor.fetchall()]

    return {
        "purchase": dict(purchase),
        "items": items
    }


@router.post("/", status_code=201)
def create_purchase(
    data: PurchaseCreate,
    current_user: dict = ManagerOrAdmin
):
    """Create a new purchase. Admin and Manager only."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                INSERT INTO purchases
                    (supplier_id, purchase_date, notes)
                VALUES (%s, NOW(), %s)
                RETURNING *
            """, (data.supplier_id, data.notes))

            new_purchase = dict(cursor.fetchone())

        conn.commit()

    return {
        "message": "Purchase created successfully",
        "purchase": new_purchase
    }


@router.post("/items", status_code=201)
def add_purchase_item(
    data: PurchaseItemCreate,
    current_user: dict = ManagerOrAdmin
):
    """Add purchase item and update inventory. Admin and Manager only."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:

            cursor.execute("""
                SELECT purchase_id
                FROM purchases
                WHERE purchase_id = %s
                FOR UPDATE
            """, (data.purchase_id,))

            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Purchase not found"
                )

            cursor.execute("""
                SELECT product_id
                FROM products
                WHERE product_id = %s
                FOR UPDATE
            """, (data.product_id,))

            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Product not found"
                )

            # line_total is generated automatically by Neon.
            cursor.execute("""
                INSERT INTO purchase_items
                    (purchase_id, product_id, quantity, unit_cost)
                VALUES (%s, %s, %s, %s)
                RETURNING *
            """, (
                data.purchase_id,
                data.product_id,
                data.quantity,
                data.unit_cost
            ))

            new_item = dict(cursor.fetchone())

            cursor.execute("""
                SELECT quantity
                FROM inventory
                WHERE product_id = %s
                FOR UPDATE
            """, (data.product_id,))

            cursor.execute("""
                INSERT INTO inventory (product_id, quantity)
                VALUES (%s, %s)
                ON CONFLICT (product_id)
                DO UPDATE SET
                    quantity = inventory.quantity + EXCLUDED.quantity,
                    updated_at = NOW()
                RETURNING *
            """, (data.product_id, data.quantity))

            updated_inventory = dict(cursor.fetchone())

            cursor.execute("""
                UPDATE purchases
                SET total_amount = (
                    SELECT COALESCE(SUM(line_total), 0)
                    FROM purchase_items
                    WHERE purchase_id = %s
                )
                WHERE purchase_id = %s
                RETURNING total_amount
            """, (data.purchase_id, data.purchase_id))
            updated_total = cursor.fetchone()["total_amount"]

        conn.commit()

    return {
        "message": "Purchase item added and inventory updated successfully",
        "purchase_item": new_item,
        "inventory": updated_inventory,
        "total_amount": updated_total
    }
