"""Cross-engine integration tests (SQLite always; PostgreSQL & MySQL via env URLs)."""

import os
import shutil
from pathlib import Path
from typing import List, Tuple

import pytest

from t2s.db.adapters.base import DatabaseAdapter
from t2s.db.adapters.sql_transpile import validate_sql_for_dialect
from t2s.db.adapters.sqlalchemy_adapter import (
    MySQLAdapter,
    PostgresAdapter,
    SQLAlchemyAdapter,
    scrub_dsn_credentials,
)
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
from t2s.serving.service import Text2SQLService
from t2s.write.coordinator import WriteCoordinator

CHINOOK = Path("db/seeds/chinook.sqlite")

DEMO_QUESTIONS: List[Tuple[str, str, int]] = [
    ("How many artists?", "SELECT COUNT(*) FROM Artist;", 275),
    ("How many albums?", "SELECT COUNT(*) FROM Album;", 347),
    ("How many tracks?", "SELECT COUNT(*) FROM Track;", 3503),
    ("How many genres?", "SELECT COUNT(*) FROM Genre;", 25),
    ("How many customers?", "SELECT COUNT(*) FROM Customer;", 59),
    ("How many invoices?", "SELECT COUNT(*) FROM Invoice;", 412),
    ("How many employees?", "SELECT COUNT(*) FROM Employee;", 8),
    ("How many media types?", "SELECT COUNT(*) FROM MediaType;", 5),
    ("How many playlists?", "SELECT COUNT(*) FROM Playlist;", 18),
    ("How many invoice lines?", "SELECT COUNT(*) FROM InvoiceLine;", 2240),
]


def _run_10_demo_and_write_suite(adapter: DatabaseAdapter, tmp_path: Path) -> None:
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(tmp_path))
    for q, sql, expected_cnt in DEMO_QUESTIONS:
        svc.backend.generate = lambda msgs, _sql=sql, **kw: [{"text": _sql}]  # type: ignore[method-assign]
        res = svc.process_query_with_adapter(adapter, q)
        assert res["allowed"], f"{adapter.dialect} blocked {q}: {res['reasons']}"
        assert int(res["rows"][0][0]) == expected_cnt, f"{adapter.dialect} mismatch for {q}"

    # Read-only guarantee: attempting DML directly on execute_read must fail
    q_tbl = "`Artist`" if adapter.dialect == "mysql" else '"Artist"'
    q_pk = "`ArtistId`" if adapter.dialect == "mysql" else '"ArtistId"'
    ro_fail = adapter.execute_read(f"DELETE FROM {q_tbl} WHERE {q_pk} = 1;")
    assert not ro_fail.success

    # Confirmed write + rollback verification
    wc = WriteCoordinator(
        db_path=getattr(adapter, "db_path", None),
        db_id=adapter.db_id,
        service=svc,
        allow_writes=True,
        adapter=adapter,
    )
    prompts = iter(["y", "n"])
    rollback_res = wc.handle_text_request(
        'add a new artist with Name="Integration Rollback Band"',
        input_fn=lambda _: next(prompts),
        print_fn=lambda _: None,
    )
    assert rollback_res is not None and rollback_res["status"] == "rolled_back"
    assert int(adapter.execute_read(f"SELECT COUNT(*) FROM {q_tbl};").rows[0][0]) == 275


@pytest.mark.integration
def test_multidb_integration_sqlite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("T2S_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("T2S_WRITE_AUDIT_LOG", str(tmp_path / "write_audit.jsonl"))
    db_copy = tmp_path / "chinook.sqlite"
    shutil.copy2(CHINOOK, db_copy)
    adapter = SQLiteAdapter(db_copy, db_id="chinook")
    _run_10_demo_and_write_suite(adapter, tmp_path)


def _verify_readonly_role_and_validator(ro_adapter: SQLAlchemyAdapter, ro_password: str) -> None:
    """Prove SELECT works, validator blocks DML/DDL, DB role blocks DML/DDL, and no creds leak."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    q_tbl = "`Artist`" if ro_adapter.dialect == "mysql" else '"Artist"'
    q_col = "`Name`" if ro_adapter.dialect == "mysql" else '"Name"'
    q_pk = "`ArtistId`" if ro_adapter.dialect == "mysql" else '"ArtistId"'

    sel_res = ro_adapter.execute_read(f"SELECT COUNT(*) FROM {q_tbl};")
    assert sel_res.success and int(sel_res.rows[0][0]) == 275

    dangerous_stmts = [
        f"INSERT INTO {q_tbl} ({q_pk}, {q_col}) VALUES (99999, 'Evil');",
        f"UPDATE {q_tbl} SET {q_col} = 'Evil' WHERE {q_pk} = 1;",
        f"DELETE FROM {q_tbl} WHERE {q_pk} = 1;",
        f"DROP TABLE {q_tbl};",
    ]
    engine = ro_adapter.get_engine()
    checked_count = 0
    for stmt in dangerous_stmts:
        verdict = validate_sql_for_dialect(stmt, dialect=ro_adapter.dialect)
        assert not verdict.allowed, f"Validator failed to block {stmt}"

        ro_res = ro_adapter.execute_read(stmt)
        assert not ro_res.success, f"execute_read unexpectedly succeeded for {stmt}"
        assert ro_password not in (ro_res.error or "")

        # Bypass validator AND execute_read to prove the DB read-only role itself rejects DML/DDL.
        with pytest.raises(SQLAlchemyError) as exc_info:
            with engine.begin() as conn:
                conn.execute(text(stmt))
        assert ro_password not in scrub_dsn_credentials(str(exc_info.value))
        checked_count += 1

    assert checked_count == 4
    assert ro_password not in repr({k: v for k, v in ro_adapter.__dict__.items() if k != "engine"})


def _verify_connection_api_live(admin_url: str, ro_url: str, db_type: str, tmp_path: Path) -> None:
    """Verify /v1/connections, privilege warning, /v1/databases/{id}/tree, /v1/query, and no password leaks."""
    from urllib.parse import urlparse

    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient

    import t2s.serving.app as app_mod
    from t2s.serving.connections import ConnectionManager

    os.environ["CONNECTION_ENC_KEY"] = Fernet.generate_key().decode("utf-8")
    os.environ["DISABLE_AUTH"] = "true"
    os.environ["ENV"] = "development"

    orig_mgr = app_mod.connection_manager
    app_mod.connection_manager = ConnectionManager(
        store_path=str(tmp_path / f"{db_type}_conns.json")
    )
    client = TestClient(app_mod.app)

    try:
        # 1. Admin account test -> can_write=True + privilege_warning
        ap = urlparse(admin_url)
        t_admin = client.post(
            "/v1/connections/test",
            json={
                "name": f"live_{db_type}_admin",
                "db_type": db_type,
                "host": ap.hostname or "",
                "port": ap.port,
                "database": ap.path.lstrip("/"),
                "username": ap.username or "",
                "password": ap.password or "",
            },
        )
        assert t_admin.status_code == 200 and t_admin.json()["ok"] is True
        assert t_admin.json()["can_write"] is True
        assert t_admin.json()["privilege_warning"]
        if ap.password:
            assert ap.password not in t_admin.text

        # 2. Save read-only connection -> can_write=False, query works, writes blocked, no password leak
        rp = urlparse(ro_url)
        c_ro = client.post(
            "/v1/connections",
            json={
                "name": f"live_{db_type}_ro",
                "db_type": db_type,
                "host": rp.hostname or "",
                "port": rp.port,
                "database": rp.path.lstrip("/"),
                "username": rp.username or "",
                "password": rp.password or "",
            },
        )
        assert c_ro.status_code == 200
        conn_id = c_ro.json()["connection"]["id"]
        assert c_ro.json()["connection"]["can_write"] is False
        if rp.password:
            assert rp.password not in c_ro.text

        lst = client.get("/v1/connections")
        assert lst.status_code == 200
        if rp.password:
            assert rp.password not in lst.text

        tree = client.get(f"/v1/databases/{conn_id}/tree")
        assert tree.status_code == 200 and len(tree.json()["tables"]) == 11

        orig_gen = app_mod.service.backend.generate
        try:
            app_mod.service.backend.generate = lambda msgs, **kw: [  # type: ignore[method-assign]
                {"text": "SELECT COUNT(*) FROM Artist;"}
            ]
            q_ok = client.post(
                "/v1/query", json={"db_id": conn_id, "question": "How many artists?"}
            )
            assert q_ok.status_code == 200 and q_ok.json()["allowed"] is True
            assert int(q_ok.json()["rows"][0][0]) == 275

            app_mod.service.backend.generate = lambda msgs, **kw: [  # type: ignore[method-assign]
                {"text": "DROP TABLE Artist;"}
            ]
            q_blk = client.post("/v1/query", json={"db_id": conn_id, "question": "Drop artist"})
            assert q_blk.status_code == 200 and q_blk.json()["allowed"] is False
        finally:
            app_mod.service.backend.generate = orig_gen  # type: ignore[method-assign]

        assert client.delete(f"/v1/connections/{conn_id}").status_code == 200
    finally:
        app_mod.connection_manager = orig_mgr


@pytest.mark.integration
def test_multidb_integration_postgres(tmp_path: Path) -> None:
    pg_url = os.getenv("T2S_TEST_PG_URL", "")
    if not pg_url:
        pytest.skip("T2S_TEST_PG_URL not set; skipping live PostgreSQL integration test")
    adapter = PostgresAdapter(url=pg_url, db_id="chinook_pg")
    _run_10_demo_and_write_suite(adapter, tmp_path)

    pg_ro_url = os.getenv("T2S_TEST_PG_RO_URL", "")
    if pg_ro_url:
        ro_pw = os.getenv("T2S_TEST_RO_PASSWORD", "t2s_ro_test_password")
        ro_adapter = PostgresAdapter(url=pg_ro_url, db_id="chinook_pg_ro")
        _verify_readonly_role_and_validator(ro_adapter, ro_pw)
        _verify_connection_api_live(pg_url, pg_ro_url, "postgres", tmp_path)


@pytest.mark.integration
def test_multidb_integration_mysql(tmp_path: Path) -> None:
    mysql_url = os.getenv("T2S_TEST_MYSQL_URL", "")
    if not mysql_url:
        pytest.skip("T2S_TEST_MYSQL_URL not set; skipping live MySQL integration test")
    adapter = MySQLAdapter(url=mysql_url, db_id="chinook_mysql")
    _run_10_demo_and_write_suite(adapter, tmp_path)

    mysql_ro_url = os.getenv("T2S_TEST_MYSQL_RO_URL", "")
    if mysql_ro_url:
        ro_pw = os.getenv("T2S_TEST_RO_PASSWORD", "t2s_ro_test_password")
        ro_adapter = MySQLAdapter(url=mysql_ro_url, db_id="chinook_mysql_ro")
        _verify_readonly_role_and_validator(ro_adapter, ro_pw)
        _verify_connection_api_live(mysql_url, mysql_ro_url, "mysql", tmp_path)


def test_seed_multidb_sql_split_and_url_normalization() -> None:
    """Verify seed_multidb.py keeps DO $$ blocks intact and normalizes driver schemes."""
    from scripts.seed_multidb import _normalize_sa_url, split_sql_statements

    assert _normalize_sa_url("postgresql://u:p@h:5432/db").startswith("postgresql+psycopg://")
    assert _normalize_sa_url("mysql://u:p@h:3306/db").startswith("mysql+pymysql://")

    pg_sql = Path("deploy/sql/readonly_role_postgres.sql").read_text(encoding="utf-8")
    pg_stmts = split_sql_statements(pg_sql)
    assert pg_stmts[0].startswith("DO $$") and pg_stmts[0].endswith("$$")
    assert len(pg_stmts) >= 9

    my_sql = Path("deploy/sql/readonly_role_mysql.sql").read_text(encoding="utf-8")
    my_stmts = split_sql_statements(my_sql)
    assert len(my_stmts) == 5
