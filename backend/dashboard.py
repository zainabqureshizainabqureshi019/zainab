"""Read-only dashboard summary APIs for Smart Inventory."""

from fastapi import APIRouter, Depends
from psycopg2.extras import RealDictCursor

from backend.auth import require_roles
from backend.database import get_connection

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])
AdminOrManager = Depends(require_roles("admin", "manager", "viewer"))


@router.get("/summary")
def get_dashboard_summary(current_user: dict = AdminOrManager):
    """Return dashboard metrics and recent activity without changing data."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                SELECT
                    COUNT(*) FILTER (WHERE active = TRUE) AS active_products,
                    COUNT(*) AS all_products
                FROM products
            """)
            product_counts = dict(cursor.fetchone())

            cursor.execute("""
                SELECT
                    COALESCE(SUM(COALESCE(i.quantity, 0)), 0) AS units_in_stock,
                    COUNT(*) FILTER (
                        WHERE COALESCE(i.quantity, 0) <= p.reorder_level
                    ) AS low_stock_items,
                    COALESCE(SUM(COALESCE(i.quantity, 0) * p.cost_price), 0)
                        AS inventory_value
                FROM products p
                LEFT JOIN inventory i ON i.product_id = p.product_id
                WHERE p.active = TRUE
            """)
            stock = dict(cursor.fetchone())

            cursor.execute("SELECT COUNT(*) AS total_categories FROM categories")
            categories = dict(cursor.fetchone())

            cursor.execute("""
                SELECT
                    COALESCE(SUM(total_amount), 0) AS todays_sales,
                    COUNT(*) AS todays_sale_count
                FROM sales
                WHERE sale_date::date = CURRENT_DATE
            """)
            today = dict(cursor.fetchone())

            cursor.execute("""
                SELECT COALESCE(SUM(total_amount), 0) AS total_sales
                FROM sales
            """)
            sales_total = dict(cursor.fetchone())

            cursor.execute("""
                SELECT COALESCE(SUM(total_amount), 0) AS total_purchases
                FROM purchases
            """)
            purchases_total = dict(cursor.fetchone())

            cursor.execute("""
                SELECT COALESCE(SUM(
                    si.quantity * (si.unit_price - p.cost_price)
                ), 0) AS profit
                FROM sale_items si
                JOIN products p ON p.product_id = si.product_id
            """)
            profit = dict(cursor.fetchone())

            cursor.execute("""
                SELECT
                    sale_date::date AS date,
                    COALESCE(SUM(total_amount), 0) AS sales
                FROM sales
                WHERE sale_date >= CURRENT_DATE - INTERVAL '6 days'
                GROUP BY sale_date::date
                ORDER BY date
            """)
            sales_trend = [dict(row) for row in cursor.fetchall()]

            cursor.execute("""
                SELECT p.product_id, p.name,
                       COALESCE(i.quantity, 0) AS quantity,
                       p.reorder_level
                FROM products p
                LEFT JOIN inventory i ON i.product_id = p.product_id
                WHERE p.active = TRUE
                  AND COALESCE(i.quantity, 0) <= p.reorder_level
                ORDER BY COALESCE(i.quantity, 0), p.name
                LIMIT 10
            """)
            low_stock = [dict(row) for row in cursor.fetchall()]

            cursor.execute("""
                SELECT s.sale_id, s.sale_date, s.total_amount,
                       CASE WHEN %s = 'viewer' THEN 'Customer' ELSE COALESCE(c.name, 'Walk-in') END AS customer_name
                FROM sales s
                LEFT JOIN customers c ON c.customer_id = s.customer_id
                ORDER BY s.sale_date DESC, s.sale_id DESC
                LIMIT 5
            """, (current_user["role"],))
            recent_sales = [dict(row) for row in cursor.fetchall()]

            cursor.execute("""
                SELECT p.purchase_id, p.purchase_date, p.total_amount,
                       COALESCE(s.name, 'Not assigned') AS supplier_name
                FROM purchases p
                LEFT JOIN suppliers s ON s.supplier_id = p.supplier_id
                ORDER BY p.purchase_date DESC, p.purchase_id DESC
                LIMIT 5
            """)
            recent_purchases = [dict(row) for row in cursor.fetchall()]

    return {
        "summary": {
            **product_counts,
            **stock,
            **categories,
            **today,
            **sales_total,
            **purchases_total,
            **profit,
        },
        "sales_trend": sales_trend,
        "low_stock": low_stock,
        "recent_sales": recent_sales,
        "recent_purchases": recent_purchases,
    }
