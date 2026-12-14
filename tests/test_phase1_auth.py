import os
import time

import pytest
from jose import jwt


os.environ.setdefault(
    "JWT_SECRET_KEY",
    "phase1-test-secret-key-at-least-32-characters",
)

pytestmark = pytest.mark.unit

from backend.auth import (  # noqa: E402
    JWT_ALGORITHM,
    create_access_token,
    pwd_context,
)


def test_bcrypt_hashes_verify_existing_and_new_passwords():
    existing_style_hash = pwd_context.hash("ExistingPassword123!")

    assert pwd_context.verify("ExistingPassword123!", existing_style_hash)
    assert not pwd_context.verify("WrongPassword123!", existing_style_hash)


def test_access_token_contains_expiring_subject():
    token = create_access_token(42)
    payload = jwt.decode(
        token,
        os.getenv("JWT_SECRET_KEY"),
        algorithms=[JWT_ALGORITHM],
    )

    assert payload["sub"] == "42"
    assert payload["exp"] > int(time.time())


def test_access_token_is_rejected_with_short_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "short")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")

    with pytest.raises(RuntimeError, match="at least 32 characters"):
        create_access_token(42)


def test_optional_jwt_issuer_and_audience_are_backward_compatible(monkeypatch):
    monkeypatch.setenv(
        "JWT_SECRET_KEY",
        "phase1-test-secret-key-at-least-32-characters",
    )
    monkeypatch.delenv("JWT_ISSUER", raising=False)
    monkeypatch.delenv("JWT_AUDIENCE", raising=False)

    token = create_access_token(42)
    payload = jwt.decode(
        token,
        os.getenv("JWT_SECRET_KEY"),
        algorithms=[JWT_ALGORITHM],
    )

    assert "iss" not in payload
    assert "aud" not in payload


def test_optional_jwt_issuer_and_audience_validation(monkeypatch):
    monkeypatch.setenv(
        "JWT_SECRET_KEY",
        "phase1-test-secret-key-at-least-32-characters",
    )
    monkeypatch.setenv("JWT_ISSUER", "smart-inventory")
    monkeypatch.setenv("JWT_AUDIENCE", "smart-inventory-api")

    token = create_access_token(42)
    payload = jwt.decode(
        token,
        os.getenv("JWT_SECRET_KEY"),
        algorithms=[JWT_ALGORITHM],
        issuer="smart-inventory",
        audience="smart-inventory-api",
    )

    assert payload["iss"] == "smart-inventory"
    assert payload["aud"] == "smart-inventory-api"
