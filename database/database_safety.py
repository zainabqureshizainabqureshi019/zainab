"""Fail-closed local-development database target validation."""

import ipaddress
from urllib.parse import urlparse, unquote


EXPECTED_DATABASE = "smart_inventory_dev"
EXPECTED_HOST = "127.0.0.1"
EXPECTED_PORT = 5432
EXPECTED_SEED_BATCH_ID = "pakistani-supermarket-sample-v2"


def is_loopback_address(address: str | None) -> bool:
    if address is None:
        return False
    try:
        return ipaddress.ip_address(address.split("/", 1)[0]).is_loopback
    except ValueError:
        return False


def validate_local_test_url(database_url: str) -> None:
    if not database_url:
        raise ValueError("TEST_DATABASE_URL is not configured")

    try:
        parsed = urlparse(database_url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("TEST_DATABASE_URL has an invalid URL or port") from exc

    if parsed.scheme not in {"postgresql", "postgres"}:
        raise ValueError("TEST_DATABASE_URL must use PostgreSQL")
    if parsed.query or parsed.fragment:
        raise ValueError(
            "TEST_DATABASE_URL must not include query parameters or fragments"
        )
    if parsed.hostname != EXPECTED_HOST:
        raise ValueError("TEST_DATABASE_URL must target 127.0.0.1")
    if port != EXPECTED_PORT:
        raise ValueError("TEST_DATABASE_URL must use port 5432")
    if unquote(parsed.path.lstrip("/")) != EXPECTED_DATABASE:
        raise ValueError(
            "TEST_DATABASE_URL must target the smart_inventory_dev database"
        )
