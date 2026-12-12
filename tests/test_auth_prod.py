"""Unit & endpoint tests for Phase 3: fail-closed production auth and admin gating."""

import hmac
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import t2s.serving.auth as auth_mod
from t2s.serving.app import app

STRONG_API_KEY = "prod-query-key-0123456789abcdef0123456789"
STRONG_ADMIN_KEY = "prod-admin-key-fedcba9876543210fedcba987654"


def test_production_startup_fails_closed_on_weak_or_missing_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "production")

    # 1. DISABLE_AUTH=true rejected
    monkeypatch.setenv("DISABLE_AUTH", "true")
    monkeypatch.setenv("API_KEY", STRONG_API_KEY)
    monkeypatch.setenv("ADMIN_API_KEY", STRONG_ADMIN_KEY)
    with pytest.raises(RuntimeError, match="DISABLE_AUTH"):
        auth_mod.validate_production_security_config()

    monkeypatch.setenv("DISABLE_AUTH", "false")

    # 2. Default demo-secret-key rejected
    monkeypatch.setenv("API_KEY", "demo-secret-key")
    with pytest.raises(RuntimeError, match="API_KEY"):
        auth_mod.validate_production_security_config()

    # 3. Short API_KEY (< 32 chars) rejected
    monkeypatch.setenv("API_KEY", "short-key")
    with pytest.raises(RuntimeError, match="API_KEY"):
        auth_mod.validate_production_security_config()

    # 4. Missing ADMIN_API_KEY rejected
    monkeypatch.setenv("API_KEY", STRONG_API_KEY)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ADMIN_API_KEY"):
        auth_mod.validate_production_security_config()

    # 5. Identical API_KEY and ADMIN_API_KEY rejected
    monkeypatch.setenv("ADMIN_API_KEY", STRONG_API_KEY)
    with pytest.raises(RuntimeError, match="differ"):
        auth_mod.validate_production_security_config()

    # 6. Strong distinct keys succeed
    monkeypatch.setenv("ADMIN_API_KEY", STRONG_ADMIN_KEY)
    auth_mod.validate_production_security_config()


def test_timing_safe_compare_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real_compare = hmac.compare_digest

    def spy_compare(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(auth_mod.hmac, "compare_digest", spy_compare)
    assert auth_mod.timing_safe_equals("abc", "abc") is True
    assert auth_mod.timing_safe_equals("abc", "xyz") is False
    assert len(calls) == 2


def test_admin_routes_and_upload_toggle_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("APP_PROFILE", "prod")
    monkeypatch.setenv("DISABLE_AUTH", "false")
    monkeypatch.setenv("API_KEY", STRONG_API_KEY)
    monkeypatch.setenv("ADMIN_API_KEY", STRONG_ADMIN_KEY)
    monkeypatch.setenv("ALLOW_DB_UPLOAD", "true")

    client = TestClient(app)

    # Query key cannot access /metrics or /v1/databases/upload
    assert client.get("/metrics", headers={"X-API-Key": STRONG_API_KEY}).status_code == 403
    assert client.get("/metrics", headers={"X-Admin-Key": STRONG_ADMIN_KEY}).status_code == 200

    chinook = Path("db/seeds/chinook.sqlite")
    with open(chinook, "rb") as f:
        denied_up = client.post(
            "/v1/databases/upload",
            headers={"X-API-Key": STRONG_API_KEY},
            files={"file": ("no_admin.sqlite3", f, "application/octet-stream")},
        )
    assert denied_up.status_code == 403

    # Upload disabled flag returns 403 even with admin key and hides UI upload via /v1/config
    monkeypatch.setenv("ALLOW_DB_UPLOAD", "false")
    cfg = client.get("/v1/config").json()
    assert cfg["allow_db_upload"] is False
    assert cfg["auth_required"] is True
    assert cfg["admin_key_required"] is True

    with open(chinook, "rb") as f:
        disabled_up = client.post(
            "/v1/databases/upload",
            headers={"X-Admin-Key": STRONG_ADMIN_KEY},
            files={"file": ("blocked_upload.sqlite3", f, "application/octet-stream")},
        )
    assert disabled_up.status_code == 403
