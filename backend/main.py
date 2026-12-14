
"""Main FastAPI application for Smart Inventory."""

from contextlib import asynccontextmanager

from datetime import date

from fastapi import FastAPI, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from backend.config import validate_cors_origins, validate_jwt_config

from backend.database import check_database
from backend.products import router as products_router
from backend.inventory import router as inventory_router
from backend.suppliers import router as suppliers_router
from backend.purchases import router as purchases_router
from backend.sales import router as sales_router
from backend.customers import router as customers_router
from backend.users import router as users_router
from backend.auth import router as auth_router
from backend.categories import router as categories_router
from fastapi.exceptions import RequestValidationError
from fastapi import HTTPException
import psycopg2
from psycopg2.extras import RealDictCursor

from backend.errors import (
    database_exception_handler,
    http_exception_handler,
    internal_exception_handler,
    validation_exception_handler,
)
from backend.database import get_connection
from backend.auth import require_roles


@asynccontextmanager
async def lifespan(application: FastAPI):
    validate_cors_origins()
    validate_jwt_config()
    yield


app = FastAPI(
    title="Smart Inventory & Sales Management System",
    description="Backend API for Smart Inventory",
    version="1.0.0",
    lifespan=lifespan,
)

cors_origins = validate_cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(psycopg2.Error, database_exception_handler)
app.add_exception_handler(Exception, internal_exception_handler)


# Register API routers
app.include_router(products_router)
app.include_router(inventory_router)
app.include_router(suppliers_router)
app.include_router(purchases_router)
app.include_router(sales_router)
app.include_router(customers_router)
app.include_router(users_router)
app.include_router(auth_router)
app.include_router(categories_router)


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/frontend", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


@app.get("/")
def home():
    return {
        "message": "Smart Inventory API is running",
        "status": "success"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "message": "Backend is working"
    }


@app.get("/health/database")
def database_health():
    try:
        connected = check_database()

        if connected:
            return {
                "status": "connected",
                "message": "PostgreSQL database connected successfully"
            }

        return {
            "status": "failed",
            "message": "Database connection failed"
        }

    except Exception:
        return {
            "status": "error",
            "message": "Unable to connect to database"
        }


ManagerOrAdmin = Depends(require_roles("admin", "manager"))
Authenticated = Depends(require_roles("admin", "manager", "cashier"))


@app.get("/dashboard/summary")
def dashboard_summary(current_user: dict = Authenticated):
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if current_user["role"] == "cashier":
                cursor.execute(
                    """
                    SELECT
                        (
                            SELECT COALESCE(SUM(total_amount), 0)
                            FROM sales
                            WHERE user_id = %s
                              AND (sale_date AT TIME ZONE 'Asia/Karachi')::date =
                                  (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date
                        ) AS todays_sales,
                        (
                            SELECT COUNT(*)
                            FROM sales
                            WHERE user_id = %s
                              AND (sale_date AT TIME ZONE 'Asia/Karachi')::date =
                                  (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date
                        ) AS todays_bills,
                        0 AS active_products,
                        0 AS units_in_stock,
                        0 AS low_stock_items
                    """,
                    (current_user["user_id"], current_user["user_id"]),
                )
            else:
                cursor.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM products WHERE active = TRUE) AS active_products,
                        (SELECT COALESCE(SUM(quantity), 0) FROM inventory) AS units_in_stock,
                        (
                            SELECT COUNT(*)
                            FROM products p
                            LEFT JOIN inventory i ON i.product_id = p.product_id
                            WHERE p.active = TRUE
                              AND COALESCE(i.quantity, 0) <= p.reorder_level
                        ) AS low_stock_items,
                        (
                            SELECT COALESCE(SUM(total_amount), 0)
                            FROM sales
                            WHERE (sale_date AT TIME ZONE 'Asia/Karachi')::date =
                                  (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date
                        ) AS todays_sales,
                        (
                            SELECT COUNT(*)
                            FROM sales
                            WHERE (sale_date AT TIME ZONE 'Asia/Karachi')::date =
                                  (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date
                        ) AS todays_bills
                    """
                )
            summary = dict(cursor.fetchone())

            if current_user["role"] == "cashier":
                cursor.execute(
                    """
                    SELECT
                        (sale_date AT TIME ZONE 'Asia/Karachi')::date AS date,
                        SUM(total_amount) AS sales
                    FROM sales
                    WHERE user_id = %s
                      AND (sale_date AT TIME ZONE 'Asia/Karachi')::date >=
                          ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date - 13)
                    GROUP BY (sale_date AT TIME ZONE 'Asia/Karachi')::date
                    ORDER BY date
                    """,
                    (current_user["user_id"],),
                )
            else:
                cursor.execute(
                    """
                    SELECT
                        (sale_date AT TIME ZONE 'Asia/Karachi')::date AS date,
                        SUM(total_amount) AS sales
                    FROM sales
                    WHERE (sale_date AT TIME ZONE 'Asia/Karachi')::date >=
                          ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Karachi')::date - 13)
                    GROUP BY (sale_date AT TIME ZONE 'Asia/Karachi')::date
                    ORDER BY date
                    """
                )
            sales_trend = [
                {
                    "date": str(row["date"]),
                    "sales": str(row["sales"]),
                }
                for row in cursor.fetchall()
            ]

            if current_user["role"] == "cashier":
                low_stock = []
            else:
                cursor.execute(
                    """
                    SELECT
                        p.product_id,
                        p.name,
                        COALESCE(i.quantity, 0) AS quantity,
                        p.reorder_level
                    FROM products p
                    LEFT JOIN inventory i ON i.product_id = p.product_id
                    WHERE p.active = TRUE
                      AND COALESCE(i.quantity, 0) <= p.reorder_level
                    ORDER BY quantity, p.name
                    LIMIT 10
                    """
                )
                low_stock = [dict(row) for row in cursor.fetchall()]

            if current_user["role"] == "cashier":
                cursor.execute(
                    """
                    SELECT sale_id, customer_id, sale_date,
                           payment_method, total_amount
                    FROM sales
                    WHERE user_id = %s
                    ORDER BY sale_date DESC, sale_id DESC
                    LIMIT 5
                    """,
                    (current_user["user_id"],),
                )
                recent_sales = [dict(row) for row in cursor.fetchall()]
                recent_purchases = []
            else:
                cursor.execute(
                    """
                    SELECT s.sale_id, s.customer_id, c.name AS customer_name,
                           s.sale_date, s.payment_method, s.total_amount
                    FROM sales s
                    LEFT JOIN customers c ON c.customer_id = s.customer_id
                    ORDER BY s.sale_date DESC, s.sale_id DESC
                    LIMIT 5
                    """
                )
                recent_sales = [dict(row) for row in cursor.fetchall()]

                cursor.execute(
                    """
                    SELECT pu.purchase_id, pu.supplier_id, s.name AS supplier_name,
                           pu.purchase_date, pu.total_amount, pu.notes
                    FROM purchases pu
                    LEFT JOIN suppliers s ON s.supplier_id = pu.supplier_id
                    ORDER BY pu.purchase_date DESC, pu.purchase_id DESC
                    LIMIT 5
                    """
                )
                recent_purchases = [dict(row) for row in cursor.fetchall()]

            if current_user["role"] == "cashier":
                cursor.execute(
                    """
                    SELECT
                        0 AS total_categories,
                        0 AS inventory_value,
                        COALESCE((
                            SELECT SUM(total_amount)
                            FROM sales
                            WHERE user_id = %s
                        ), 0) AS total_sales,
                        0 AS total_purchases,
                        COALESCE((
                            SELECT SUM(
                                si.line_total
                                - (si.quantity * p.cost_price)
                            )
                            FROM sales s
                            JOIN sale_items si ON si.sale_id = s.sale_id
                            JOIN products p ON p.product_id = si.product_id
                            WHERE s.user_id = %s
                        ), 0) AS profit
                    """,
                    (current_user["user_id"], current_user["user_id"]),
                )
            else:
                cursor.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM categories) AS total_categories,
                        (
                            SELECT COALESCE(SUM(i.quantity * p.cost_price), 0)
                            FROM inventory i
                            JOIN products p ON p.product_id = i.product_id
                            WHERE p.active = TRUE
                        ) AS inventory_value,
                        (SELECT COALESCE(SUM(total_amount), 0) FROM sales) AS total_sales,
                        (
                            SELECT COALESCE(SUM(total_amount), 0)
                            FROM purchases
                        ) AS total_purchases,
                        COALESCE((
                            SELECT SUM(
                                si.line_total
                                - (si.quantity * p.cost_price)
                            )
                            FROM sale_items si
                            JOIN products p ON p.product_id = si.product_id
                        ), 0) AS profit
                    """
                )
            totals = dict(cursor.fetchone())
            summary.update(totals)

    return {
        "summary": summary,
        "sales_trend": sales_trend,
        "low_stock": low_stock,
        "recent_sales": recent_sales,
        "recent_purchases": recent_purchases,
    }


@app.get("/reports/sales")
def sales_report(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    current_user: dict = ManagerOrAdmin,
):
    where = ["TRUE"]
    params: list[object] = []
    if from_date is not None:
        where.append("(s.sale_date AT TIME ZONE 'Asia/Karachi')::date >= %s")
        params.append(from_date)
    if to_date is not None:
        where.append("(s.sale_date AT TIME ZONE 'Asia/Karachi')::date <= %s")
        params.append(to_date)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            status_code=422,
            detail="from_date must be on or before to_date",
        )

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                f"""
                WITH daily_sales AS (
                    SELECT
                        (s.sale_date AT TIME ZONE 'Asia/Karachi')::date AS date,
                        COUNT(*) AS bills,
                        COALESCE(SUM(s.total_amount), 0) AS revenue
                    FROM sales s
                    WHERE {' AND '.join(where)}
                    GROUP BY (s.sale_date AT TIME ZONE 'Asia/Karachi')::date
                ),
                daily_profit AS (
                    SELECT
                        (s.sale_date AT TIME ZONE 'Asia/Karachi')::date AS date,
                        COALESCE(SUM(
                            si.line_total - (si.quantity * p.cost_price)
                        ), 0) AS profit
                    FROM sales s
                    JOIN sale_items si ON si.sale_id = s.sale_id
                    JOIN products p ON p.product_id = si.product_id
                    WHERE {' AND '.join(where)}
                    GROUP BY (s.sale_date AT TIME ZONE 'Asia/Karachi')::date
                )
                SELECT
                    daily_sales.date,
                    daily_sales.bills,
                    daily_sales.revenue,
                    COALESCE(daily_profit.profit, 0) AS profit
                FROM daily_sales
                LEFT JOIN daily_profit USING (date)
                ORDER BY daily_sales.date
                """,
                tuple(params + params),
            )
            return [dict(row) for row in cursor.fetchall()]


@app.get("/reports/purchases")
def purchase_report(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    current_user: dict = ManagerOrAdmin,
):
    where = ["TRUE"]
    params: list[object] = []
    if from_date is not None:
        where.append("(purchase_date AT TIME ZONE 'Asia/Karachi')::date >= %s")
        params.append(from_date)
    if to_date is not None:
        where.append("(purchase_date AT TIME ZONE 'Asia/Karachi')::date <= %s")
        params.append(to_date)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            status_code=422,
            detail="from_date must be on or before to_date",
        )

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                f"""
                SELECT
                    (purchase_date AT TIME ZONE 'Asia/Karachi')::date AS date,
                    COUNT(*) AS purchases,
                    COALESCE(SUM(total_amount), 0) AS amount
                FROM purchases
                WHERE {' AND '.join(where)}
                GROUP BY (purchase_date AT TIME ZONE 'Asia/Karachi')::date
                ORDER BY date
                """,
                tuple(params),
            )
            return [dict(row) for row in cursor.fetchall()]


@app.get("/reports/inventory")
def inventory_report(current_user: dict = ManagerOrAdmin):
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT
                    p.product_id,
                    p.name,
                    p.sku,
                    p.reorder_level,
                    COALESCE(i.quantity, 0) AS quantity,
                    CASE
                        WHEN COALESCE(i.quantity, 0) <= p.reorder_level
                        THEN TRUE
                        ELSE FALSE
                    END AS low_stock
                FROM products p
                LEFT JOIN inventory i ON i.product_id = p.product_id
                WHERE p.active = TRUE
                ORDER BY p.name
                """
            )
            return [dict(row) for row in cursor.fetchall()]
