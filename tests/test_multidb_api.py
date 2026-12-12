"""Tests for Phase 4: PostgreSQL & MySQL HTTP API routing, DSN scrubbing, and SQL role templates."""

import json
import shutil
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

import t2s.serving.app as app_mod
from t2s.db.adapters.sqlalchemy_adapter import SQLAlchemyAdapter, scrub_dsn_credentials


def test_scrub_dsn_credentials() -> None:
    raw = "FATAL: password authentication failed for postgresql://t2s_user:MySecretPw99@db.internal:5432/prod"
    scrubbed = scrub_dsn_credentials(raw)
    assert "MySecretPw99" not in scrubbed
    assert "t2s_user:[REDACTED]@db.internal:5432/prod" in scrubbed


def test_http_api_routes_adapter_and_hides_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_copy = tmp_path / "chinook_pg_api.sqlite"
    shutil.copy2("db/seeds/chinook.sqlite", db_copy)
    engine = sa.create_engine(f"sqlite:///{db_copy.as_posix()}", future=True)

    secret_pw = "SuperSecretPostgresPass123"
    adapter = SQLAlchemyAdapter(
        url=f"postgresql://readonly_role:{secret_pw}@db.internal:5432/chinook_prod",
        db_id="prod_pg",
        engine=engine,
    )

    monkeypatch.setenv("DISABLE_AUTH", "true")
    monkeypatch.setenv("ENV", "development")
    app_mod.service.db_registry.register_adapter("prod_pg", adapter)
    try:
        # Mock backend SQL output cleanly
        monkeypatch.setattr(
            app_mod.service.backend,
            "generate",
            lambda msgs, **kw: [{"text": "SELECT Name FROM Artist ORDER BY Name LIMIT 3;"}],
        )

        client = TestClient(app_mod.app)

        # 1. /v1/databases never leaks URLs or passwords
        dbs_res = client.get("/v1/databases")
        assert dbs_res.status_code == 200
        assert secret_pw not in dbs_res.text
        assert "db.internal" not in dbs_res.text
        pg_entry = next(d for d in dbs_res.json()["databases"] if d["db_id"] == "prod_pg")
        assert pg_entry["dialect"] == "postgres"
        assert pg_entry["table_count"] == 11

        # 2. /v1/databases/prod_pg/info and /schema work
        info_res = client.get("/v1/databases/prod_pg/info")
        assert info_res.status_code == 200
        assert info_res.json()["dialect"] == "postgres"
        assert secret_pw not in info_res.text

        sch_res = client.get("/v1/databases/prod_pg/schema")
        assert sch_res.status_code == 200
        assert "CREATE TABLE Artist" in sch_res.json()["schema_ddl"]

        # 3. /v1/query executes read-only via adapter transpilation
        q_res = client.post(
            "/v1/query",
            json={"db_id": "prod_pg", "question": "Top 3 artists alphabetically"},
        )
        assert q_res.status_code == 200
        q_data = q_res.json()
        assert q_data["allowed"] is True
        assert q_data["row_count"] == 3
        assert secret_pw not in json.dumps(q_data)

        # 4. Write/DML blocked on /v1/query even for adapter DB
        monkeypatch.setattr(
            app_mod.service.backend,
            "generate",
            lambda msgs, **kw: [{"text": "DELETE FROM Artist WHERE ArtistId = 1;"}],
        )
        dml_res = client.post(
            "/v1/query",
            json={"db_id": "prod_pg", "question": "Delete artist 1"},
        )
        assert dml_res.status_code == 200
        assert dml_res.json()["allowed"] is False
    finally:
        app_mod.service.db_registry._adapters.pop("prod_pg", None)


def test_readonly_role_sql_templates_present_and_safe() -> None:
    pg_sql = Path("deploy/sql/readonly_role_postgres.sql").read_text(encoding="utf-8")
    my_sql = Path("deploy/sql/readonly_role_mysql.sql").read_text(encoding="utf-8")
    assert "GRANT SELECT" in pg_sql
    assert "REVOKE INSERT, UPDATE, DELETE" in pg_sql
    assert "pg_read_server_files" in pg_sql
    assert "<CHANGE_ME_STRONG_PASSWORD>" in pg_sql

    assert "GRANT SELECT" in my_sql
    assert "REVOKE ALL PRIVILEGES" in my_sql
    assert "<CHANGE_ME_STRONG_PASSWORD>" in my_sql
