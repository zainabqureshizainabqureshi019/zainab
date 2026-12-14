import importlib
from urllib.parse import parse_qs, urlsplit

import pytest

import backend.database as database


pytestmark = pytest.mark.unit


class FakeCursor:
    def __init__(self, result=(1,)):
        self.result = result
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, statement):
        self.statements.append(statement)

    def fetchone(self):
        return self.result


class FakeConnection:
    def __init__(self, cursor=None):
        self.fake_cursor = cursor or FakeCursor()
        self.rollback_called = False
        self.close_called = False
        self.commit_called = False

    def cursor(self):
        return self.fake_cursor

    def rollback(self):
        self.rollback_called = True

    def close(self):
        self.close_called = True

    def commit(self):
        self.commit_called = True


def test_get_database_url_requires_configuration(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")

    with pytest.raises(RuntimeError, match="DATABASE_URL is missing"):
        database.get_database_url()


def test_get_database_url_defaults_loopback_sslmode_without_losing_query(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@127.0.0.1/test_db?application_name=unit-test",
    )

    result = urlsplit(database.get_database_url())

    assert result.hostname == "127.0.0.1"
    assert result.path == "/test_db"
    assert parse_qs(result.query) == {
        "application_name": ["unit-test"],
        "sslmode": ["prefer"],
    }


def test_get_database_url_preserves_explicit_sslmode(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@127.0.0.1/test_db?sslmode=verify-full",
    )

    result = urlsplit(database.get_database_url())

    assert parse_qs(result.query)["sslmode"] == ["verify-full"]


def test_get_database_url_defaults_remote_sslmode_to_require(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@db.example.com/test_db",
    )

    result = urlsplit(database.get_database_url())

    assert parse_qs(result.query)["sslmode"] == ["require"]


def test_get_connection_sets_timezone_and_closes_without_implicit_commit(
    monkeypatch,
):
    connection = FakeConnection()
    connect_calls = []

    def fake_connect(url, **kwargs):
        connect_calls.append((url, kwargs))
        return connection

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@127.0.0.1/test_db?sslmode=verify-full",
    )
    monkeypatch.setattr(database.psycopg2, "connect", fake_connect)

    with database.get_connection() as actual_connection:
        assert actual_connection is connection

    assert connect_calls == [
        (
            "postgresql://test-user@127.0.0.1/test_db?sslmode=verify-full",
            {"connect_timeout": 10},
        )
    ]
    assert connection.fake_cursor.statements == [
        "SET TIME ZONE 'Asia/Karachi'"
    ]
    assert connection.close_called
    assert not connection.rollback_called
    assert not connection.commit_called


def test_get_connection_rolls_back_and_closes_after_error(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@127.0.0.1/test_db",
    )
    monkeypatch.setattr(
        database.psycopg2,
        "connect",
        lambda *args, **kwargs: connection,
    )

    with pytest.raises(RuntimeError, match="query failed"):
        with database.get_connection():
            raise RuntimeError("query failed")

    assert connection.rollback_called
    assert connection.close_called


def test_check_database_runs_select_one(monkeypatch):
    cursor = FakeCursor()
    connection = FakeConnection(cursor)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://test-user@127.0.0.1/test_db",
    )
    monkeypatch.setattr(
        database.psycopg2,
        "connect",
        lambda *args, **kwargs: connection,
    )

    assert database.check_database()
    assert cursor.statements == [
        "SET TIME ZONE 'Asia/Karachi'",
        "SELECT 1",
    ]
    assert connection.close_called


def test_all_backend_database_helper_imports_succeed(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:8501")

    for module_name in (
        "backend.auth",
        "backend.users",
        "backend.products",
        "backend.suppliers",
        "backend.main",
        "backend.sales",
        "backend.inventory",
        "backend.purchases",
        "backend.categories",
        "backend.customers",
    ):
        importlib.import_module(module_name)
