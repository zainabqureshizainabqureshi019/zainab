"""Startup environment and security configuration validation."""

import os
from urllib.parse import urlsplit


BUSINESS_TIMEZONE = "Asia/Karachi"


def get_business_timezone() -> str:
    return BUSINESS_TIMEZONE


def validate_cors_origins() -> list[str]:
    environment = os.getenv("ENVIRONMENT", "development").strip().lower()
    configured = os.getenv("CORS_ORIGINS", "").strip()

    if not configured:
        if environment in {"production", "prod"}:
            raise RuntimeError(
                "CORS_ORIGINS is required when ENVIRONMENT=production."
            )
        return ["http://localhost:8501", "http://127.0.0.1:8501"]

    origins = [origin.strip() for origin in configured.split(",") if origin.strip()]
    if not origins:
        raise RuntimeError("CORS_ORIGINS must contain at least one origin.")
    if "*" in origins:
        raise RuntimeError("CORS_ORIGINS must not contain wildcard origins.")

    for origin in origins:
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise RuntimeError("CORS_ORIGINS contains an invalid origin.")
        if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise RuntimeError("CORS_ORIGINS entries must be origin URLs only.")

    return origins


def validate_jwt_config() -> tuple[str, int]:
    secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY is required.")
    placeholder_secrets = {
        "replace-with-a-long-random-secret",
        "change-me",
        "changeme",
        "example",
        "your-jwt-secret",
    }
    if secret.lower() in placeholder_secrets:
        raise RuntimeError("JWT_SECRET_KEY is set to an insecure placeholder.")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 characters.")

    raw_expiry = os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60").strip()
    try:
        expiry = int(raw_expiry)
    except ValueError as exc:
        raise RuntimeError(
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer."
        ) from exc

    if expiry <= 0:
        raise RuntimeError(
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer."
        )

    return secret, expiry
