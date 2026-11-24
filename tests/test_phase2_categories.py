import os
from contextlib import nullcontext

import psycopg2
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError


os.environ.setdefault(
    "JWT_SECRET_KEY",
    "phase2-test-secret-key-at-least-32-characters",
)
os.environ.setdefault("CORS_ORIGINS", "http://localhost:8501")
os.environ.setdefault("ENVIRONMENT", "development")

from backend.auth import get_current_user
from backend.categories import CategoryCreate, CategoryUpdate
from backend.main import app
import backend.categories as category_module


pytestmark = pytest.mark.unit


class DuplicateIntegrityError(psycopg2.IntegrityError):
    pgcode = "23505"


class FakeCursor:
    def __init__(
        self,
        rows=None,
        one=None,
        duplicate=False,
        missing=False,
        category_exists=False,
        products_exist=False,
    ):
        self.rows = rows or []
        self.one = one
        self.duplicate = duplicate
        self.missing = missing
        self.category_exists = category_exists
        self.products_exist = products_exist
        self.executed_sql = ""
        self.executed_params = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, sql, params=None):
        self.executed_sql = " ".join(sql.split())
        self.executed_params = params

        if self.duplicate and "INSERT INTO categories" in sql:
            raise DuplicateIntegrityError("duplicate key")
        if self.duplicate and "UPDATE categories" in sql:
            raise DuplicateIntegrityError("duplicate key")
        if "FROM categories" in sql and "LOWER(name)" in sql:
            self.one = (
                {"category_id": 1}
                if self.category_exists
                else None
            )
        if "FROM products" in sql and "category_id" in sql:
            self.one = ({"?column?": 1} if self.products_exist else None)
        if "DELETE FROM categories" in sql:
            self.one = (
                {"category_id": 1, "name": "Dairy"}
                if not self.missing
                else None
            )

    def fetchall(self):
        return self.rows

    def fetchone(self):
        if self.missing:
            return None
        return self.one


class FakeConnection:
    def __init__(self, cursor):
        self.fake_cursor = cursor
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self, *args, **kwargs):
        return self.fake_cursor

    def commit(self):
        self.committed = True


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": 1,
        "username": "test-admin",
        "role": "admin",
    }
    yield TestClient(app)
    app.dependency_overrides.clear()


def install_fake_connection(monkeypatch, cursor):
    connection = FakeConnection(cursor)
    monkeypatch.setattr(
        category_module,
        "get_connection",
        lambda: nullcontext(connection),
    )
    return connection


def test_category_name_is_trimmed_and_validated():
    category = CategoryCreate(name="  Dairy  ")
    assert category.name == "Dairy"

    with pytest.raises(ValidationError):
        CategoryCreate(name="   ")

    with pytest.raises(ValidationError):
        CategoryUpdate(name="")


def test_category_list_supports_search_and_pagination(client, monkeypatch):
    cursor = FakeCursor(
        rows=[{"category_id": 1, "name": "Dairy", "created_at": None}],
    )
    install_fake_connection(monkeypatch, cursor)

    response = client.get(
        "/categories/",
        params={"search": "  Dairy  ", "page": 2, "page_size": 10},
    )

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Dairy"
    assert "ILIKE" in cursor.executed_sql
    assert cursor.executed_params == ("%Dairy%", 10, 10)


def test_category_create_duplicate_returns_conflict(client, monkeypatch):
    cursor = FakeCursor(duplicate=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.post(
        "/categories/",
        json={"name": "Dairy"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


def test_category_validation_returns_consistent_error(client, monkeypatch):
    response = client.post(
        "/categories/",
        json={"name": ""},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_category_delete_requires_admin(client, monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": 2,
        "username": "test-manager",
        "role": "manager",
    }
    cursor = FakeCursor(
        one={"category_id": 1, "name": "Dairy"},
    )
    install_fake_connection(monkeypatch, cursor)

    response = client.delete("/categories/1")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_category_update_duplicate_returns_conflict(client, monkeypatch):
    cursor = FakeCursor(duplicate=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.put(
        "/categories/1",
        json={"name": "Dairy"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


def test_category_get_missing_returns_consistent_not_found(client, monkeypatch):
    cursor = FakeCursor(missing=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.get("/categories/999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_category_invalid_pagination_returns_validation_error(client, monkeypatch):
    response = client.get(
        "/categories/",
        params={"page": 0, "page_size": 101},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_category_delete_commits_and_returns_category(client, monkeypatch):
    cursor = FakeCursor(
        one={"category_id": 1, "name": "Dairy"},
    )
    connection = install_fake_connection(monkeypatch, cursor)

    response = client.delete("/categories/1")

    assert response.status_code == 200
    assert response.json()["category"]["category_id"] == 1
    assert connection.committed


def test_category_delete_with_assigned_products_returns_conflict(client, monkeypatch):
    cursor = FakeCursor(
        one={"category_id": 1},
        products_exist=True,
    )
    install_fake_connection(monkeypatch, cursor)

    response = client.delete("/categories/1")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert response.json()["detail"] == (
        "Category cannot be deleted because products are assigned"
    )


def test_category_create_rejects_case_insensitive_duplicate(client, monkeypatch):
    cursor = FakeCursor(category_exists=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.post(
        "/categories/",
        json={"name": "DAIRY"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Category name already exists"


def test_category_update_rejects_case_insensitive_duplicate(client, monkeypatch):
    cursor = FakeCursor(category_exists=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.put(
        "/categories/1",
        json={"name": "dairy"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Category name already exists"


def test_category_error_preserves_detail_field(client, monkeypatch):
    cursor = FakeCursor(missing=True)
    install_fake_connection(monkeypatch, cursor)

    response = client.get("/categories/999")

    assert response.status_code == 404
    assert "detail" in response.json()
    assert "error" in response.json()
    assert response.json()["detail"] == "Category not found"


def test_category_extreme_pagination_returns_validation_error(client, monkeypatch):
    response = client.get(
        "/categories/",
        params={"page": 2147483647, "page_size": 100},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
