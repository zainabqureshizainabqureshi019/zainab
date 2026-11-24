import os

from backend.config import validate_cors_origins, validate_jwt_config

import pytest


pytestmark = pytest.mark.unit


def test_cors_origins_require_explicit_production_configuration(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)

    try:
        validate_cors_origins()
    except RuntimeError as exc:
        assert "required" in str(exc)
    else:
        raise AssertionError("Production CORS must not fall back to localhost")


def test_cors_origins_reject_wildcard(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("CORS_ORIGINS", "*")

    try:
        validate_cors_origins()
    except RuntimeError as exc:
        assert "wildcard" in str(exc)
    else:
        raise AssertionError("Wildcard CORS must be rejected")


def test_cors_origins_reject_invalid_origin(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "not-an-origin")

    try:
        validate_cors_origins()
    except RuntimeError as exc:
        assert "invalid origin" in str(exc)
    else:
        raise AssertionError("Invalid CORS origins must be rejected")


def test_jwt_secret_must_not_be_short(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "short")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")

    try:
        validate_jwt_config()
    except RuntimeError as exc:
        assert "32 characters" in str(exc)
    else:
        raise AssertionError("Short JWT secrets must be rejected")


def test_jwt_expiry_must_be_positive_integer(monkeypatch):
    monkeypatch.setenv(
        "JWT_SECRET_KEY",
        "phase1-test-secret-key-at-least-32-characters",
    )
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "not-a-number")

    try:
        validate_jwt_config()
    except RuntimeError as exc:
        assert "positive integer" in str(exc)
    else:
        raise AssertionError("Invalid JWT expiry must be rejected")


def test_placeholder_jwt_secret_is_rejected(monkeypatch):
    monkeypatch.setenv(
        "JWT_SECRET_KEY",
        "replace-with-a-long-random-secret",
    )
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")

    try:
        validate_jwt_config()
    except RuntimeError as exc:
        assert "placeholder" in str(exc)
    else:
        raise AssertionError("Known JWT placeholder secrets must be rejected")


def test_cors_origins_are_not_configured_to_allow_all():
    from backend.main import app

    cors = next(
        middleware
        for middleware in app.user_middleware
        if middleware.cls.__name__ == "CORSMiddleware"
    )
    origins = cors.kwargs["allow_origins"]

    assert "*" not in origins
