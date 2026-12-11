"""Authentication middleware, fail-closed production config validation, and API key checks."""

import hmac
import logging
import os
from typing import Optional

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

logger = logging.getLogger(__name__)

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
ADMIN_KEY_HEADER = APIKeyHeader(name="X-Admin-Key", auto_error=False)

_WEAK_DEFAULT_KEYS = {"demo-secret-key", "dev-secret-key", "changeme", "secret", "test"}
MIN_PRODUCTION_KEY_LEN = 32


def is_production_env() -> bool:
    """Return True when ENV is configured for production."""
    return os.getenv("ENV", "development").strip().lower() == "production"


def is_upload_allowed() -> bool:
    """Return True when database uploads are enabled (ALLOW_DB_UPLOAD != false)."""
    return os.getenv("ALLOW_DB_UPLOAD", "true").strip().lower() != "false"


def timing_safe_equals(provided: str, expected: str) -> bool:
    """Compare two secrets in constant time using hmac.compare_digest."""
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def validate_production_security_config() -> None:
    """Fail closed if ENV=production is missing strong API/admin keys or has auth disabled."""
    if not is_production_env():
        if os.getenv("DISABLE_AUTH", "false").lower() != "true" and not os.getenv("API_KEY"):
            logger.warning(
                "Running in development mode with fallback demo API key. Set API_KEY and ENV=production before deploying."
            )
        return

    if os.getenv("DISABLE_AUTH", "false").strip().lower() == "true":
        raise RuntimeError("Refusing to start in ENV=production with DISABLE_AUTH=true.")

    api_key = os.getenv("API_KEY", "").strip()
    if not api_key or api_key in _WEAK_DEFAULT_KEYS or len(api_key) < MIN_PRODUCTION_KEY_LEN:
        raise RuntimeError(
            f"Refusing to start in ENV=production: API_KEY must be set and >= {MIN_PRODUCTION_KEY_LEN} characters (not a default key)."
        )

    admin_key = os.getenv("ADMIN_API_KEY", "").strip()
    if not admin_key or admin_key in _WEAK_DEFAULT_KEYS or len(admin_key) < MIN_PRODUCTION_KEY_LEN:
        raise RuntimeError(
            f"Refusing to start in ENV=production: ADMIN_API_KEY must be set and >= {MIN_PRODUCTION_KEY_LEN} characters."
        )

    if timing_safe_equals(api_key, admin_key):
        raise RuntimeError(
            "Refusing to start in ENV=production: ADMIN_API_KEY must differ from API_KEY."
        )


def verify_api_key(x_api_key: Optional[str] = Security(API_KEY_HEADER)) -> str:
    """Verify caller X-API-Key header using constant-time comparison."""
    if not is_production_env() and os.getenv("DISABLE_AUTH", "false").strip().lower() == "true":
        return "unauthenticated"

    expected_key = os.getenv("API_KEY", "")
    if not expected_key and not is_production_env():
        expected_key = "demo-secret-key"

    if not expected_key or not x_api_key or not timing_safe_equals(x_api_key, expected_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
    return "authenticated"


def verify_admin_key(
    x_admin_key: Optional[str] = Security(ADMIN_KEY_HEADER),
    x_api_key: Optional[str] = Security(API_KEY_HEADER),
) -> str:
    """Verify privileged ADMIN_API_KEY for /metrics, DB upload, and DB deletion."""
    expected_admin = os.getenv("ADMIN_API_KEY", "").strip()
    candidate = x_admin_key or x_api_key or ""

    if is_production_env():
        if not expected_admin or not candidate or not timing_safe_equals(candidate, expected_admin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Valid X-Admin-Key is required for administrative endpoints in production.",
            )
        return "admin"

    if expected_admin:
        if not candidate or not timing_safe_equals(candidate, expected_admin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing X-Admin-Key header",
            )
        return "admin"

    return verify_api_key(x_api_key=x_api_key)
