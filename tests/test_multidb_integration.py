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
