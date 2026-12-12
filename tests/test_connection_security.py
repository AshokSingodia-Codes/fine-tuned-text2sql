"""Security & answer-trust tests: SSRF variants, DNS rebinding, TLS, key rotation, rate limits."""

import logging
import shutil
import socket
import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import t2s.serving.app as app_mod
from t2s.serving.connections import (
    ConnectionConfigError,
    ConnectionManager,
    SSRFProtectionError,
    build_adapter_from_fields,
    validate_connection_inputs,
    validate_db_host,
)
from t2s.serving.explain import compute_answer_trust
from t2s.serving.ratelimit import RateLimiter


def test_ssrf_ipv4_mapped_decimal_hex_octal_and_dns_rebinding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOW_PUBLIC_DB_HOSTS", raising=False)
    monkeypatch.delenv("DB_HOST_ALLOWLIST", raising=False)

    # IPv4-mapped IPv6 metadata & public IPs must be blocked
    for bad in (
        "::ffff:169.254.169.254",
        "::ffff:8.8.8.8",
        "fe80::1",
        "2852039166",  # decimal 169.254.169.254
        "0xa9fea9fe",  # hex 169.254.169.254
        "0251.0376.0251.0376",  # octal 169.254.169.254
        "0x7f.0.0.1",  # dotted hex 127.0.0.1 -> allowed unless metadata
    ):
        if bad == "0x7f.0.0.1":
            assert validate_db_host(bad) == ["127.0.0.1"]
        else:
            with pytest.raises(SSRFProtectionError):
                validate_db_host(bad)

    # DNS rebinding simulation: first resolves to 127.0.0.1, then rebinds to 169.254.169.254
    responses = iter(
        [
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))],
        ]
    )
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: next(responses))
    assert validate_db_host("rebind.internal") == ["127.0.0.1"]
    with pytest.raises(SSRFProtectionError):
        validate_db_host("rebind.internal")


def test_input_validation_and_tls_options() -> None:
    with pytest.raises(SSRFProtectionError):
        validate_connection_inputs("postgres", "user@evil.internal", 5432, "db")
    with pytest.raises(ConnectionConfigError):
        validate_connection_inputs("postgres", "127.0.0.1", 5432, "db?sslmode=disable")
    with pytest.raises(ConnectionConfigError):
        validate_connection_inputs("postgres", "127.0.0.1", 70000, "db")
    with pytest.raises(ConnectionConfigError):
        validate_connection_inputs("postgres", "127.0.0.1", 5432, "db", ssl_mode="bogus")

    # Valid TLS options pass validation and build adapters when driver is installed
    validate_connection_inputs("postgres", "127.0.0.1", 5432, "chinook", ssl_mode="verify-full")
    pytest.importorskip("psycopg")
    pg = build_adapter_from_fields(
        conn_id="tls_pg",
        db_type="postgres",
        host="127.0.0.1",
        port=5432,
        database="chinook",
        username="t2s",
        password="pw",
        ssl_mode="verify-full",
    )
    assert pg.dialect == "postgres"


def test_key_rotation_and_connection_count_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k1 = Fernet.generate_key().decode("utf-8")
    k2 = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("CONNECTION_ENC_KEY", k1)
    monkeypatch.setenv("MAX_SAVED_CONNECTIONS", "2")

    store = tmp_path / "conns.json"
    mgr = ConnectionManager(store_path=str(store))
    mgr.save_connection("c1", "sqlite", database="a.sqlite", password="pw1")
    mgr.save_connection("c2", "sqlite", database="b.sqlite", password="pw2")

    with pytest.raises(ConnectionConfigError, match="Maximum saved connections limit"):
        mgr.save_connection("c3", "sqlite", database="c.sqlite", password="pw3")

    rotated = mgr.rotate_encryption_key(k1, k2)
    assert rotated == 2

    monkeypatch.setenv("CONNECTION_ENC_KEY", k2)
    raw = store.read_text(encoding="utf-8")
    assert "pw1" not in raw and "pw2" not in raw
    import json

    data = json.loads(raw)
    assert mgr.decrypt_password(data["c1"]["encrypted_password"]) == "pw1"


def test_connection_test_rate_limit_and_no_secret_in_audit_or_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DISABLE_AUTH", "false")
    api_key = "a" * 36
    admin_key = "b" * 36
    monkeypatch.setenv("API_KEY", api_key)
    monkeypatch.setenv("ADMIN_API_KEY", admin_key)
    monkeypatch.setenv("CONNECTION_ENC_KEY", Fernet.generate_key().decode("utf-8"))

    orig_mgr = app_mod.connection_manager
    orig_rl = app_mod.connection_test_rate_limiter
    app_mod.connection_manager = ConnectionManager(store_path=str(tmp_path / "rl_conns.json"))
    app_mod.connection_test_rate_limiter = RateLimiter(requests_per_minute=2)

    db_copy = tmp_path / "c.sqlite"
    shutil.copy2("db/seeds/chinook.sqlite", db_copy)
    client = TestClient(app_mod.app)

    try:
        with caplog.at_level(logging.DEBUG):
            r1 = client.post(
                "/v1/connections/test",
                headers={"X-Admin-Key": admin_key},
                json={
                    "name": "s1",
                    "db_type": "sqlite",
                    "database": str(db_copy),
                    "password": "MySecretPassword!",
                },
            )
            r2 = client.post(
                "/v1/connections/test",
                headers={"X-Admin-Key": admin_key},
                json={
                    "name": "s1",
                    "db_type": "sqlite",
                    "database": str(db_copy),
                    "password": "MySecretPassword!",
                },
            )
            r3 = client.post(
                "/v1/connections/test",
                headers={"X-Admin-Key": admin_key},
                json={
                    "name": "s1",
                    "db_type": "sqlite",
                    "database": str(db_copy),
                    "password": "MySecretPassword!",
                },
            )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert admin_key not in caplog.text
        assert "MySecretPassword!" not in caplog.text

        # Ensure audit DB never stores raw API keys
        audit_db = Path(app_mod.default_audit_logger.db_path)
        if audit_db.exists():
            conn = sqlite3.connect(audit_db)
            rows = conn.execute(
                "SELECT api_key_hash FROM audit_logs ORDER BY rowid DESC LIMIT 5"
            ).fetchall()
            conn.close()
            for (h,) in rows:
                assert api_key not in str(h) and admin_key not in str(h)

        # Ensure built frontend JS bundle contains no hardcoded keys
        dist_dir = Path("frontend/dist/assets")
        if dist_dir.exists():
            for js in dist_dir.glob("*.js"):
                txt = js.read_text(encoding="utf-8", errors="ignore")
                assert "demo-secret-key" not in txt
    finally:
        app_mod.connection_manager = orig_mgr
        app_mod.connection_test_rate_limiter = orig_rl


def test_answer_trust_low_confidence_cues() -> None:
    trust_ok = compute_answer_trust(
        question="How many artists?",
        sql="SELECT COUNT(*) FROM Artist;",
        dialect="sqlite",
        retried=False,
        consensus_score="5/5",
    )
    assert trust_ok["low_confidence"] is False
    assert trust_ok["tables_used"] == ["Artist"]
    assert "How many artists?" in trust_ok["restated_question"]

    trust_warn = compute_answer_trust(
        question="How many albums?",
        sql="SELECT COUNT(*) FROM Album;",
        dialect="sqlite",
        retried=True,
        consensus_score="3/5",
    )
    assert trust_warn["low_confidence"] is True
    assert "repaired" in trust_warn["confidence_reason"]
    assert "3/5" in trust_warn["confidence_reason"]
