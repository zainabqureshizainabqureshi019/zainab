from pathlib import Path
import pytest


pytestmark = pytest.mark.unit


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "migrations"
    / "001_role_compatibility.sql"
)

def test_role_migration_preserves_records_and_supported_roles():
    sql = MIGRATION.read_text(encoding="utf-8")
    normalized = sql.upper()

    assert "DROP TABLE" not in normalized
    assert "DELETE FROM" not in normalized
    assert "NO AUTOMATIC ROLE REMAPPING" in normalized
    assert "RAISE EXCEPTION" in normalized
    assert "WHERE ROLE IS NULL" in normalized
    assert "NULL_ROLE_COUNT" in normalized
    assert "USERS_ROLE_CHECK" in normalized
    assert "DROP CONSTRAINT IF EXISTS USERS_ROLE_CHECK" in normalized
    assert "ALTER COLUMN ROLE SET DEFAULT 'CASHIER'" in normalized
    assert "('ADMIN', 'MANAGER', 'CASHIER')" in normalized
