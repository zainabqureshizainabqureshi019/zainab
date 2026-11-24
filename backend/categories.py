"""Category CRUD API for Smart Inventory."""

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime

from backend.auth import require_roles
from backend.database import get_connection
from backend.pagination import Pagination, get_pagination


router = APIRouter(prefix="/categories", tags=["Categories"])

ManagerOrAdmin = Depends(require_roles("admin", "manager"))


class CategoryCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=100)


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=100)


class CategoryResponse(BaseModel):
    category_id: int
    name: str
    created_at: datetime | None = None


@router.get("", response_model=list[CategoryResponse])
@router.get("/", response_model=list[CategoryResponse])
def get_categories(
    search: str | None = Query(default=None, max_length=100),
    pagination: Pagination = Depends(get_pagination),
    current_user: dict = ManagerOrAdmin,
):
    """List categories, optionally filtering by name."""

    search_value = search.strip() if search else ""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if search_value:
                cursor.execute(
                    """
                    SELECT category_id, name, created_at
                    FROM categories
                    WHERE name ILIKE %s
                    ORDER BY name
                    LIMIT %s OFFSET %s
                    """,
                    (f"%{search_value}%", pagination.page_size, pagination.offset),
                )
            else:
                cursor.execute(
                    """
                    SELECT category_id, name, created_at
                    FROM categories
                    ORDER BY name
                    LIMIT %s OFFSET %s
                    """,
                    (pagination.page_size, pagination.offset),
                )
            return [dict(row) for row in cursor.fetchall()]


@router.get("/{category_id}", response_model=CategoryResponse)
def get_category(
    category_id: int,
    current_user: dict = ManagerOrAdmin,
):
    """Retrieve one category."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT category_id, name, created_at
                FROM categories
                WHERE category_id = %s
                """,
                (category_id,),
            )
            category = cursor.fetchone()

    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")

    return dict(category)


@router.post("/", status_code=201, response_model=CategoryResponse)
def create_category(
    data: CategoryCreate,
    current_user: dict = ManagerOrAdmin,
):
    """Create a category."""

    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT category_id FROM categories "
                    "WHERE LOWER(name) = LOWER(%s)",
                    (data.name,),
                )
                if cursor.fetchone() is not None:
                    raise HTTPException(
                        status_code=409,
                        detail="Category name already exists",
                    )
                cursor.execute(
                    """
                    INSERT INTO categories (name)
                    VALUES (%s)
                    RETURNING category_id, name, created_at
                    """,
                    (data.name,),
                )
                category = dict(cursor.fetchone())
            conn.commit()
        return category
    except psycopg2.IntegrityError as exc:
        if getattr(exc, "pgcode", None) == "23505":
            raise HTTPException(
                status_code=409,
                detail="Category name already exists",
            ) from exc
        raise HTTPException(
            status_code=400,
            detail="Invalid category relationship or value",
        ) from exc


@router.put("/{category_id}", response_model=CategoryResponse)
def update_category(
    category_id: int,
    data: CategoryUpdate,
    current_user: dict = ManagerOrAdmin,
):
    """Update a category name."""

    try:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT category_id FROM categories "
                    "WHERE LOWER(name) = LOWER(%s) "
                    "AND category_id != %s",
                    (data.name, category_id),
                )
                if cursor.fetchone() is not None:
                    raise HTTPException(
                        status_code=409,
                        detail="Category name already exists",
                    )
                cursor.execute(
                    """
                    UPDATE categories
                    SET name = %s
                    WHERE category_id = %s
                    RETURNING category_id, name, created_at
                    """,
                    (data.name, category_id),
                )
                category = cursor.fetchone()
            conn.commit()
    except psycopg2.IntegrityError as exc:
        if getattr(exc, "pgcode", None) == "23505":
            raise HTTPException(
                status_code=409,
                detail="Category name already exists",
            ) from exc
        raise HTTPException(
            status_code=400,
            detail="Invalid category relationship or value",
        ) from exc

    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")

    return dict(category)


@router.delete("/{category_id}")
def delete_category(
    category_id: int,
    current_user: dict = Depends(require_roles("admin")),
):
    """Delete a category; products keep their records and lose this category."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT category_id FROM categories "
                "WHERE category_id = %s FOR UPDATE",
                (category_id,),
            )
            category_row = cursor.fetchone()
            if category_row is None:
                raise HTTPException(
                    status_code=404,
                    detail="Category not found",
                )

            cursor.execute(
                "SELECT 1 FROM products "
                "WHERE category_id = %s LIMIT 1",
                (category_id,),
            )
            if cursor.fetchone() is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Category cannot be deleted because products are assigned",
                )

            cursor.execute(
                """
                DELETE FROM categories
                WHERE category_id = %s
                RETURNING category_id, name
                """,
                (category_id,),
            )
            category = cursor.fetchone()
        conn.commit()

    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")

    return {
        "message": "Category deleted successfully",
        "category": dict(category),
    }
