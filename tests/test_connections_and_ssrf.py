"""Tests for Phase A: Fernet connection manager, SSRF protection, privilege checks, and explain."""

import logging
import shutil
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import t2s.serving.app as app_mod
from t2s.serving.connections import (
    ConnectionConfigError,
    ConnectionManager,
    SSRFProtectionError,
    get_docker_localhost_hint,
    render_readonly_user_sql,
    scrub_secret,
    validate_db_host,
)
from t2s.serving.explain import check_explain_cost_for_sqlite, explain_sql_plain_english


def test_fernet_encryption_at_rest_and_prod_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("CONNECTION_ENC_KEY", key)
    monkeypatch.setenv("ENV", "production")

    store_file = tmp_path / "connections.json"
    mgr = ConnectionManager(store_path=str(store_file))
    secret_pw = "UltraSecretDbPass!42"
    saved = mgr.save_connection(
        name="prod_pg",
        db_type="postgres",
        host="10.0.0.5",
        port=5432,
        database="analytics",
        username="t2s_ro",
        password=secret_pw,
        can_write=False,
    )

    assert "password" not in saved
    assert "encrypted_password" not in saved
    raw_disk = store_file.read_text(encoding="utf-8")
    assert secret_pw not in raw_disk
    assert "gAAAA" in raw_disk  # Fernet ciphertext prefix

    # Production without CONNECTION_ENC_KEY must fail closed when encrypting/decrypting
    monkeypatch.delenv("CONNECTION_ENC_KEY", raising=False)
    mgr_nokey = ConnectionManager(store_path=str(tmp_path / "conn2.json"))
    with pytest.raises(ConnectionConfigError):
        mgr_nokey.encrypt_password("anything")


def test_ssrf_protection_and_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOW_PUBLIC_DB_HOSTS", raising=False)
    monkeypatch.delenv("DB_HOST_ALLOWLIST", raising=False)

    # Loopback & private allowed by default
    assert validate_db_host("127.0.0.1") == ["127.0.0.1"]
    assert validate_db_host("10.1.2.3") == ["10.1.2.3"]

    # Cloud metadata / link-local ALWAYS blocked (even with ALLOW_PUBLIC_DB_HOSTS=true)
    with pytest.raises(SSRFProtectionError):
        validate_db_host("169.254.169.254")

    monkeypatch.setenv("ALLOW_PUBLIC_DB_HOSTS", "true")
    with pytest.raises(SSRFProtectionError):
        validate_db_host("169.254.169.254")
    assert validate_db_host("8.8.8.8") == ["8.8.8.8"]

    # Default blocks public IPs
    monkeypatch.setenv("ALLOW_PUBLIC_DB_HOSTS", "false")
    with pytest.raises(SSRFProtectionError):
        validate_db_host("8.8.8.8")

    # DB_HOST_ALLOWLIST restricts even private IPs
    monkeypatch.setenv("DB_HOST_ALLOWLIST", "127.0.0.1,192.168.1.0/24")
    assert validate_db_host("127.0.0.1") == ["127.0.0.1"]
    with pytest.raises(SSRFProtectionError):
        validate_db_host("10.1.2.3")


def test_docker_localhost_hint_and_secret_scrubbing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNNING_IN_DOCKER", "true")
    hint = get_docker_localhost_hint("localhost")
    assert hint is not None and "host.docker.internal" in hint
    assert get_docker_localhost_hint("10.0.0.5") is None

    err = "FATAL: password authentication failed for postgresql://admin:MyRawPw99@127.0.0.1:5432/db"
    scrubbed = scrub_secret(err, "MyRawPw99")
    assert "MyRawPw99" not in scrubbed
    assert "[REDACTED]" in scrubbed


def test_connections_endpoints_auth_ssrf_and_sqlite_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DISABLE_AUTH", "false")
    monkeypatch.setenv("API_KEY", "a" * 36)
    monkeypatch.setenv("ADMIN_API_KEY", "b" * 36)
    monkeypatch.setenv("CONNECTION_ENC_KEY", Fernet.generate_key().decode("utf-8"))

    # Use isolated ConnectionManager for test
    orig_mgr = app_mod.connection_manager
    app_mod.connection_manager = ConnectionManager(store_path=str(tmp_path / "test_conns.json"))
    db_copy = tmp_path / "sample.sqlite"
    shutil.copy2("db/seeds/chinook.sqlite", db_copy)

    client = TestClient(app_mod.app)
    admin_hdrs = {"X-Admin-Key": "b" * 36}
    user_hdrs = {"X-API-Key": "a" * 36}

    try:
        # 1. Admin key required in production
        assert client.get("/v1/connections").status_code in (401, 403)
        assert client.get("/v1/connections", headers=user_hdrs).status_code == 403

        # 2. SSRF test on 169.254.169.254 blocked
        ssrf_res = client.post(
            "/v1/connections/test",
            headers=admin_hdrs,
            json={
                "name": "meta",
                "db_type": "postgres",
                "host": "169.254.169.254",
                "port": 5432,
                "database": "meta",
                "username": "u",
                "password": "SecretSSRFPassword",
            },
        )
        assert ssrf_res.status_code == 400
        assert "SecretSSRFPassword" not in ssrf_res.text

        # 3. Create SQLite connection + list + tree + readonly SQL + delete
        with caplog.at_level(logging.INFO):
            create_res = client.post(
                "/v1/connections",
                headers=admin_hdrs,
                json={
                    "name": "local_chinook",
                    "db_type": "sqlite",
                    "database": str(db_copy),
                },
            )
        assert create_res.status_code == 200
        conn_id = create_res.json()["connection"]["id"]
        assert create_res.json()["table_count"] == 11

        list_res = client.get("/v1/connections", headers=admin_hdrs)
        assert list_res.status_code == 200
        assert any(c["id"] == conn_id for c in list_res.json()["connections"])

        tree_res = client.get(f"/v1/databases/{conn_id}/tree")
        assert tree_res.status_code == 200
        assert len(tree_res.json()["tables"]) == 11
        assert any(t["name"] == "Artist" for t in tree_res.json()["tables"])

        ro_sql_res = client.post(
            "/v1/connections/readonly-sql",
            headers=admin_hdrs,
            json={"db_type": "postgres", "database": "analytics_db"},
        )
        assert ro_sql_res.status_code == 200
        assert "CREATE ROLE t2s_readonly" in ro_sql_res.json()["sql"]
        assert "analytics_db" in ro_sql_res.json()["sql"]

        del_res = client.delete(f"/v1/connections/{conn_id}", headers=admin_hdrs)
        assert del_res.status_code == 200
        assert app_mod.service.db_registry.get_adapter(conn_id) is None
    finally:
        app_mod.connection_manager = orig_mgr


def test_explain_plain_english_and_cost_guard() -> None:
    sql = "SELECT Name FROM Artist JOIN Album ON Artist.ArtistId = Album.ArtistId WHERE Name LIKE '%A%' ORDER BY Name LIMIT 10;"
    text = explain_sql_plain_english(sql, dialect="sqlite")
    assert "Artist" in text and "Album" in text
    assert "joined" in text and "filtered" in text and "capped at 10" in text

    # Multiple full table scans trigger cost warning on SQLite Chinook
    warn = check_explain_cost_for_sqlite(
        Path("db/seeds/chinook.sqlite"),
        "SELECT COUNT(*) FROM Track CROSS JOIN InvoiceLine;",
    )
    assert warn is not None and "Cost warning" in warn

    assert "SELECT" in render_readonly_user_sql("mysql", "orders_db")
