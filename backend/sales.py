
"""Sales Management APIs for Smart Inventory."""

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg2.extras import RealDictCursor
from datetime import datetime
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from backend.database import get_connection
from backend.auth import get_current_user
from backend.pagination import Pagination, get_pagination
from backend.idempotency import (
    canonical_decimal,
    ensure_checkout_migration,
    hash_request,
    is_missing_migration_error,
    validate_replay_items,
)


router = APIRouter(prefix="/sales", tags=["Sales"])


class SaleCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    customer_id: int | None = Field(default=None, gt=0)
    payment_method: str = Field(..., min_length=1)


class SaleItemCreate(BaseModel):
    sale_id: int = Field(..., gt=0)
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)
    # Retained for backward compatibility. It is validated but ignored.
    unit_price: float | None = Field(default=None, ge=0)


class CheckoutCartItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int = Field(..., gt=0, strict=True)
    quantity: int = Field(..., gt=0, strict=True)


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    customer_id: int | None = Field(default=None, gt=0, strict=True)
    payment_method: Literal["Cash", "Card", "Bank transfer", "Other"]
    items: list[CheckoutCartItem] = Field(..., min_length=1)

    @model_validator(mode="after")
    def aggregate_duplicate_items(self):
        quantities: dict[int, int] = {}
        for item in self.items:
            aggregated_quantity = (
                quantities.get(item.product_id, 0) + item.quantity
            )
            if aggregated_quantity > 2147483647:
                raise ValueError(
                    "Aggregated quantity exceeds PostgreSQL INTEGER limits"
                )
            quantities[item.product_id] = aggregated_quantity

        self.items = [
            CheckoutCartItem(product_id=product_id, quantity=quantity)
            for product_id, quantity in sorted(quantities.items())
        ]
        return self


class CheckoutItemResponse(BaseModel):
    sale_item_id: int
    product_id: int
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CheckoutResponse(BaseModel):
    sale_id: int
    customer_id: int | None
    user_id: int
    sale_date: datetime
    payment_method: str
    total_amount: Decimal
    items: list[CheckoutItemResponse]


def check_sale_access(sale, current_user):
    """Allow Admin/Manager all sales and Cashier only own sales."""

    if (
        current_user["role"] == "cashier"
        and sale["user_id"] != current_user["user_id"]
    ):
        raise HTTPException(
            status_code=403,
            detail="You can only access your own sales"
        )


@router.get("/")
def get_sales(
    pagination: Pagination = Depends(get_pagination),
    current_user: dict = Depends(get_current_user),
):
    """Get sales according to user role."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:

            if current_user["role"] == "cashier":
                cursor.execute("""
                    SELECT
                        s.sale_id,
                        s.customer_id,
                        c.name AS customer_name,
                        s.user_id,
                        s.sale_date,
                        s.payment_method,
                        s.total_amount
                    FROM sales s
                    LEFT JOIN customers c
                        ON s.customer_id = c.customer_id
                    WHERE s.user_id = %s
                    ORDER BY s.sale_id DESC
                    LIMIT %s OFFSET %s
                """, (
                    current_user["user_id"],
                    pagination.page_size,
                    pagination.offset,
                ))

            else:
                cursor.execute("""
                    SELECT
                        s.sale_id,
                        s.customer_id,
                        c.name AS customer_name,
                        s.user_id,
                        s.sale_date,
                        s.payment_method,
                        s.total_amount
                    FROM sales s
                    LEFT JOIN customers c
                        ON s.customer_id = c.customer_id
                    ORDER BY s.sale_id DESC
                    LIMIT %s OFFSET %s
                """, (pagination.page_size, pagination.offset))

            return [dict(row) for row in cursor.fetchall()]


@router.get("/catalog")
def get_sale_catalog(
    current_user: dict = Depends(get_current_user),
):
    """Get active products and stock for cashier checkout."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT
                    p.product_id,
                    p.name,
                    p.sku,
                    p.sale_price,
                    COALESCE(i.quantity, 0) AS stock
                FROM products p
                LEFT JOIN inventory i ON i.product_id = p.product_id
                WHERE p.active = TRUE
                ORDER BY p.name, p.product_id
                """
            )
            products = [dict(row) for row in cursor.fetchall()]

    return products


@router.post("/checkout", status_code=201, response_model=CheckoutResponse)
def checkout_sale(
    data: CheckoutRequest,
    current_user: dict = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Create a complete sale atomically using server-side product prices."""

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

    ordered_items = {
        item.product_id: item.quantity
        for item in data.items
    }
    ordered_ids = sorted(ordered_items)
    request_hash = hash_request({
        "customer_id": data.customer_id,
        "payment_method": data.payment_method,
        "items": [
            {
                "product_id": product_id,
                "quantity": ordered_items[product_id],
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
                    SELECT sale_id, customer_id, user_id, sale_date,
                           payment_method, total_amount, request_hash
                    FROM sales
                    WHERE idempotency_key = %s AND user_id = %s
                    FOR SHARE
                    """,
                    (idempotency_key, current_user["user_id"]),
                )
                existing_sale = cursor.fetchone()
                if existing_sale is not None:
                    existing_sale = dict(existing_sale)
                    if existing_sale["request_hash"] != request_hash:
                        raise HTTPException(
                            status_code=409,
                            detail="Idempotency-Key was already used with a different request",
                        )
                    cursor.execute(
                        """
                        SELECT sale_item_id, product_id, quantity,
                               unit_price, line_total
                        FROM sale_items
                        WHERE sale_id = %s
                        ORDER BY sale_item_id
                        FOR SHARE
                        """,
                        (existing_sale["sale_id"],),
                    )
                    existing_items = [dict(row) for row in cursor.fetchall()]
                    expected_items = [
                        (product_id, ordered_items[product_id])
                        for product_id in ordered_ids
                    ]
                    validate_replay_items(
                        transaction_kind="sale",
                        transaction_id=int(existing_sale["sale_id"]),
                        header_total=existing_sale["total_amount"],
                        existing_items=existing_items,
                        expected_items=expected_items,
                    )
                    conn.commit()
                    replay = {
                        "sale_id": int(existing_sale["sale_id"]),
                        "customer_id": (
                            int(existing_sale["customer_id"])
                            if existing_sale["customer_id"] is not None
                            else None
                        ),
                        "user_id": int(existing_sale["user_id"]),
                        "sale_date": existing_sale["sale_date"],
                        "payment_method": str(existing_sale["payment_method"]),
                        "total_amount": Decimal(str(existing_sale["total_amount"])),
                        "items": [
                            {
                                "sale_item_id": int(item["sale_item_id"]),
                                "product_id": int(item["product_id"]),
                                "quantity": int(item["quantity"]),
                                "unit_price": Decimal(str(item["unit_price"])),
                                "line_total": Decimal(str(item["line_total"])),
                            }
                            for item in existing_items
                        ],
                    }
                    return JSONResponse(
                        status_code=200,
                        content=jsonable_encoder(replay),
                    )

            if data.customer_id is not None:
                cursor.execute(
                    """
                    SELECT customer_id
                    FROM customers
                    WHERE customer_id = %s
                    FOR KEY SHARE
                    """,
                    (data.customer_id,),
                )
                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Customer not found",
                    )

            cursor.execute(
                """
                SELECT product_id, name, sale_price, active
                FROM products
                WHERE product_id = ANY(%s)
                ORDER BY product_id
                FOR UPDATE
                """,
                (ordered_ids,),
            )
            products = {
                row["product_id"]: dict(row)
                for row in cursor.fetchall()
            }

            if len(products) != len(ordered_ids):
                raise HTTPException(
                    status_code=404,
                    detail="One or more products were not found",
                )

            inactive_ids = [
                product_id
                for product_id in ordered_ids
                if not products[product_id]["active"]
            ]
            if inactive_ids:
                raise HTTPException(
                    status_code=400,
                    detail="One or more products are inactive",
                )

            cursor.execute(
                """
                SELECT product_id, quantity
                FROM inventory
                WHERE product_id = ANY(%s)
                ORDER BY product_id
                FOR UPDATE
                """,
                (ordered_ids,),
            )
            inventory = {
                row["product_id"]: int(row["quantity"])
                for row in cursor.fetchall()
            }

            missing_inventory = [
                product_id
                for product_id in ordered_ids
                if product_id not in inventory
            ]
            if missing_inventory:
                raise HTTPException(
                    status_code=404,
                    detail="Inventory not found for one or more products",
                )

            insufficient_ids = [
                product_id
                for product_id in ordered_ids
                if inventory[product_id] < ordered_items[product_id]
            ]
            if insufficient_ids:
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient stock for one or more products",
                )

            if idempotency_key is None:
                cursor.execute(
                    """
                    INSERT INTO sales
                        (customer_id, user_id, sale_date,
                         payment_method, total_amount)
                    VALUES (%s, %s, NOW(), %s, 0)
                    RETURNING sale_id, customer_id, user_id,
                              sale_date, payment_method, total_amount
                    """,
                    (
                        data.customer_id,
                        current_user["user_id"],
                        data.payment_method,
                    ),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO sales
                        (customer_id, user_id, sale_date,
                         payment_method, total_amount, idempotency_key, request_hash)
                    VALUES (%s, %s, NOW(), %s, 0, %s, %s)
                    ON CONFLICT (user_id, idempotency_key)
                    WHERE idempotency_key IS NOT NULL
                    DO NOTHING
                    RETURNING sale_id, customer_id, user_id,
                              sale_date, payment_method, total_amount
                    """,
                    (
                        data.customer_id,
                        current_user["user_id"],
                        data.payment_method,
                        idempotency_key,
                        request_hash,
                    ),
                )
                inserted_sale = cursor.fetchone()
                conflict_detected = inserted_sale is None
                if inserted_sale is None:
                    cursor.execute(
                        """
                        SELECT sale_id, customer_id, user_id, sale_date,
                               payment_method, total_amount, request_hash
                        FROM sales
                        WHERE idempotency_key = %s AND user_id = %s
                            FOR SHARE
                        """,
                        (idempotency_key, current_user["user_id"]),
                    )
                    inserted_sale = cursor.fetchone()
                sale = dict(inserted_sale)
                if conflict_detected:
                    if sale["request_hash"] != request_hash:
                        raise HTTPException(
                            status_code=409,
                            detail="Idempotency-Key was already used with a different request",
                        )
                    cursor.execute(
                        """
                        SELECT sale_item_id, product_id, quantity,
                               unit_price, line_total
                        FROM sale_items
                        WHERE sale_id = %s
                        ORDER BY sale_item_id
                        FOR SHARE
                        """,
                        (sale["sale_id"],),
                    )
                    replay_items = [dict(row) for row in cursor.fetchall()]
                    expected_items = [
                        (product_id, ordered_items[product_id])
                        for product_id in ordered_ids
                    ]
                    validate_replay_items(
                        transaction_kind="sale",
                        transaction_id=int(sale["sale_id"]),
                        header_total=sale["total_amount"],
                        existing_items=replay_items,
                        expected_items=expected_items,
                    )
                    conn.commit()
                    replay = {
                        "sale_id": int(sale["sale_id"]),
                        "customer_id": (
                            int(sale["customer_id"])
                            if sale["customer_id"] is not None
                            else None
                        ),
                        "user_id": int(sale["user_id"]),
                        "sale_date": sale["sale_date"],
                        "payment_method": str(sale["payment_method"]),
                        "total_amount": Decimal(str(sale["total_amount"])),
                        "items": [
                            {
                                "sale_item_id": int(item["sale_item_id"]),
                                "product_id": int(item["product_id"]),
                                "quantity": int(item["quantity"]),
                                "unit_price": Decimal(str(item["unit_price"])),
                                "line_total": Decimal(str(item["line_total"])),
                            }
                            for item in replay_items
                        ],
                    }
                    return JSONResponse(
                        status_code=200,
                        content=jsonable_encoder(replay),
                    )
            if idempotency_key is None:
                sale = dict(cursor.fetchone())
            sale_id = int(sale["sale_id"])

            response_items: list[dict] = []
            total = Decimal("0")

            for product_id in ordered_ids:
                quantity = ordered_items[product_id]
                unit_price = Decimal(str(products[product_id]["sale_price"]))

                cursor.execute(
                    """
                    INSERT INTO sale_items
                        (sale_id, product_id, quantity, unit_price)
                    VALUES (%s, %s, %s, %s)
                    RETURNING sale_item_id, product_id, quantity,
                              unit_price, line_total
                    """,
                    (
                        sale_id,
                        product_id,
                        quantity,
                        unit_price,
                    ),
                )
                sale_item = dict(cursor.fetchone())

                cursor.execute(
                    """
                    UPDATE inventory
                    SET quantity = quantity - %s,
                        updated_at = NOW()
                    WHERE product_id = %s
                      AND quantity >= %s
                    """,
                    (
                        quantity,
                        product_id,
                        quantity,
                    ),
                )
                if cursor.rowcount != 1:
                    raise HTTPException(
                        status_code=409,
                        detail="Stock changed while completing checkout",
                    )

                line_total = Decimal(str(sale_item["line_total"]))
                total += line_total
                response_items.append({
                    "sale_item_id": int(sale_item["sale_item_id"]),
                    "product_id": int(sale_item["product_id"]),
                    "quantity": int(sale_item["quantity"]),
                    "unit_price": Decimal(str(sale_item["unit_price"])),
                    "line_total": line_total,
                })

            cursor.execute(
                """
                UPDATE sales
                SET total_amount = %s
                WHERE sale_id = %s
                RETURNING sale_id, customer_id, user_id,
                          sale_date, payment_method, total_amount
                """,
                (total, sale_id),
            )
            sale = dict(cursor.fetchone())

        conn.commit()

    return {
        "sale_id": int(sale["sale_id"]),
        "customer_id": (
            int(sale["customer_id"])
            if sale["customer_id"] is not None
            else None
        ),
        "user_id": int(sale["user_id"]),
        "sale_date": sale["sale_date"],
        "payment_method": str(sale["payment_method"]),
        "total_amount": Decimal(str(sale["total_amount"])),
        "items": response_items,
    }


@router.get("/{sale_id}")
def get_sale_by_id(
    sale_id: int,
    current_user: dict = Depends(get_current_user)
):
    """Get one sale with items, subject to role permissions."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:

            cursor.execute("""
                SELECT
                    s.sale_id,
                    s.customer_id,
                    c.name AS customer_name,
                    s.user_id,
                    s.sale_date,
                    s.payment_method,
                    s.total_amount
                FROM sales s
                LEFT JOIN customers c
                    ON s.customer_id = c.customer_id
                WHERE s.sale_id = %s
            """, (sale_id,))

            sale = cursor.fetchone()

            if sale is None:
                raise HTTPException(
                    status_code=404,
                    detail="Sale not found"
                )

            check_sale_access(sale, current_user)

            cursor.execute("""
                SELECT
                    si.sale_item_id,
                    si.sale_id,
                    si.product_id,
                    p.name AS product_name,
                    si.quantity,
                    si.unit_price,
                    si.line_total
                FROM sale_items si
                JOIN products p
                    ON si.product_id = p.product_id
                WHERE si.sale_id = %s
                ORDER BY si.sale_item_id
            """, (sale_id,))

            items = [dict(row) for row in cursor.fetchall()]

    return {
        "sale": dict(sale),
        "items": items
    }


@router.post("/", status_code=201)
def create_sale(
    data: SaleCreate,
    current_user: dict = Depends(get_current_user)
):
    """Create a sale for the authenticated user."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                INSERT INTO sales
                    (customer_id, user_id, sale_date,
                     payment_method, total_amount)
                VALUES (%s, %s, NOW(), %s, 0)
                RETURNING *
            """, (
                data.customer_id,
                current_user["user_id"],
                data.payment_method
            ))

            new_sale = dict(cursor.fetchone())

        conn.commit()

    return {
        "message": "Sale created successfully",
        "sale": new_sale
    }


@router.post("/items", status_code=201)
def add_sale_item(
    data: SaleItemCreate,
    current_user: dict = Depends(get_current_user)
):
    """Add sale item using the authoritative database price."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:

            # Check sale exists and retrieve its owner.
            cursor.execute("""
                SELECT sale_id, user_id
                FROM sales
                WHERE sale_id = %s
            """, (data.sale_id,))

            sale = cursor.fetchone()

            if sale is None:
                raise HTTPException(
                    status_code=404,
                    detail="Sale not found"
                )

            check_sale_access(sale, current_user)

            cursor.execute("""
                SELECT product_id, sale_price, active
                FROM products
                WHERE product_id = %s
                FOR UPDATE
            """, (data.product_id,))

            product = cursor.fetchone()
            if product is None:
                raise HTTPException(
                    status_code=404,
                    detail="Product not found"
                )
            if not product["active"]:
                raise HTTPException(
                    status_code=400,
                    detail="Product is inactive"
                )

            authoritative_price = Decimal(str(product["sale_price"]))

            # Lock stock record to prevent simultaneous stock changes.
            cursor.execute("""
                SELECT quantity
                FROM inventory
                WHERE product_id = %s
                FOR UPDATE
            """, (data.product_id,))

            stock = cursor.fetchone()

            if stock is None:
                raise HTTPException(
                    status_code=404,
                    detail="Inventory record not found for this product"
                )

            if stock["quantity"] < data.quantity:
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient stock available"
                )

            # line_total is generated automatically by the database.
            cursor.execute("""
                INSERT INTO sale_items
                    (sale_id, product_id, quantity, unit_price)
                VALUES (%s, %s, %s, %s)
                RETURNING *
            """, (
                data.sale_id,
                data.product_id,
                data.quantity,
                authoritative_price
            ))

            new_item = dict(cursor.fetchone())

            # Reduce inventory stock.
            cursor.execute("""
                UPDATE inventory
                SET quantity = quantity - %s,
                    updated_at = NOW()
                WHERE product_id = %s
                  AND quantity >= %s
                RETURNING *
            """, (data.quantity, data.product_id, data.quantity))

            if cursor.rowcount != 1:
                raise HTTPException(
                    status_code=409,
                    detail="Stock changed while adding sale item"
                )

            updated_inventory = dict(cursor.fetchone())

            # Recalculate sale total.
            cursor.execute("""
                UPDATE sales
                SET total_amount = (
                    SELECT COALESCE(SUM(line_total), 0)
                    FROM sale_items
                    WHERE sale_id = %s
                )
                WHERE sale_id = %s
                RETURNING total_amount
            """, (data.sale_id, data.sale_id))

            updated_total = cursor.fetchone()["total_amount"]

        conn.commit()

    return {
        "message": "Sale item added and inventory updated successfully",
        "sale_item": new_item,
        "inventory": updated_inventory,
        "total_amount": updated_total
    }
