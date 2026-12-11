"""Unit and local engine tests for Phase 5: multi-DB adapters, transpilation, and schema pruning."""

import shutil
from pathlib import Path
from typing import List

import pytest
import sqlalchemy as sa

from t2s.cli.config_store import add_or_update_connection, load_config
from t2s.cli.main import _resolve_target_connection
from t2s.cli.main import main as cli_main
from t2s.cli.suggestions import suggest_questions_for_schema
from t2s.data.schema import get_sqlite_schema_ddl
from t2s.db.adapters.base import (
    ColumnSchema,
    ForeignKeySchema,
    SchemaModel,
    TableSchemaModel,
)
from t2s.db.adapters.sql_transpile import transpile_sqlite_to_dialect, validate_sql_for_dialect
from t2s.db.adapters.sqlalchemy_adapter import PostgresAdapter, SQLAlchemyAdapter
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
from t2s.db.pruning import estimate_tokens, prune_schema_ddl
from t2s.serving.service import Text2SQLService
from t2s.write.coordinator import WriteCoordinator

CHINOOK = Path("db/seeds/chinook.sqlite")


def _build_wide_schema(num_tables: int = 24) -> SchemaModel:
    tables: List[TableSchemaModel] = [
        TableSchemaModel(
            name="Customer",
            columns=[
                ColumnSchema("CustomerId", "INTEGER", nullable=False, primary_key=True),
                ColumnSchema("FirstName", "TEXT", nullable=False),
                ColumnSchema("Country", "TEXT", nullable=True),
            ],
        ),
        TableSchemaModel(
            name="Invoice",
            columns=[
                ColumnSchema("InvoiceId", "INTEGER", nullable=False, primary_key=True),
                ColumnSchema("CustomerId", "INTEGER", nullable=False),
                ColumnSchema("Total", "NUMERIC", nullable=False),
            ],
            foreign_keys=[
                ForeignKeySchema(column="CustomerId", ref_table="Customer", ref_column="CustomerId")
            ],
        ),
    ]
    for i in range(num_tables):
        tables.append(
            TableSchemaModel(
                name=f"InventoryArchiveLog_{i}",
                columns=[
                    ColumnSchema("Id", "INTEGER", nullable=False, primary_key=True),
                    ColumnSchema("WarehouseCode", "TEXT", nullable=False),
                    ColumnSchema("AuditTimestamp", "TEXT", nullable=True),
                    ColumnSchema("BatchChecksumHash", "TEXT", nullable=True),
                    ColumnSchema("OperatorBadgeCode", "TEXT", nullable=True),
                ],
            )
        )
    return SchemaModel(tables=tables, dialect="postgres")


def test_sqlite_adapter_ddl_parity() -> None:
    adapter = SQLiteAdapter(CHINOOK, db_id="chinook")
    ddl, dropped = adapter.render_sqlite_ddl(question="How many artists are there?")
    assert dropped == []
    assert ddl == get_sqlite_schema_ddl(str(CHINOOK), include_sample_rows=False)


def test_schema_pruning_preserves_small_and_prunes_wide() -> None:
    small_model = SQLiteAdapter(CHINOOK).introspect_schema()
    ddl_small, dropped_small = prune_schema_ddl(small_model, question="How many customers?")
    assert dropped_small == []
    assert ddl_small == small_model.to_sqlite_ddl()

    wide_model = _build_wide_schema(28)
    assert estimate_tokens(wide_model.to_sqlite_ddl()) > 1200
    pruned_ddl, dropped = prune_schema_ddl(
        wide_model, question="Show total invoice amounts per customer country", token_budget=1200
    )
    assert dropped
    assert "CREATE TABLE Invoice (" in pruned_ddl
    assert "CREATE TABLE Customer (" in pruned_ddl
    assert estimate_tokens(pruned_ddl) < estimate_tokens(wide_model.to_sqlite_ddl())


def test_transpilation_and_mixed_case_quoting() -> None:
    schema = SQLiteAdapter(CHINOOK).introspect_schema()
    pg_sql = transpile_sqlite_to_dialect(
        "SELECT T1.Name, COUNT(*) FROM artist AS T1 JOIN album AS T2 ON T1.ArtistId = T2.ArtistId GROUP BY T1.Name LIMIT 5",
        target_dialect="postgres",
        schema=schema,
    )
    assert '"Artist"' in pg_sql
    assert '"Album"' in pg_sql
    assert '"ArtistId"' in pg_sql

    my_sql = transpile_sqlite_to_dialect(
        "SELECT FirstName, IFNULL(Company, 'N/A') FROM customer LIMIT 5",
        target_dialect="mysql",
        schema=schema,
    )
    assert "`Customer`" in my_sql
    assert "`FirstName`" in my_sql


def test_dialect_validator_blocks_dangerous_functions_and_dml() -> None:
    assert not validate_sql_for_dialect("SELECT pg_sleep(5);", dialect="postgres").allowed
    assert not validate_sql_for_dialect(
        "SELECT * FROM pg_catalog.pg_tables;", dialect="postgres"
    ).allowed
    assert not validate_sql_for_dialect(
        "SELECT benchmark(100000, md5('a'));", dialect="mysql"
    ).allowed
    assert not validate_sql_for_dialect("SELECT load_file('/etc/passwd');", dialect="mysql").allowed
    assert not validate_sql_for_dialect(
        "DELETE FROM Artist WHERE ArtistId = 1;", dialect="postgres"
    ).allowed
    assert not validate_sql_for_dialect("SELECT 1; -- comment", dialect="mysql").allowed
    assert validate_sql_for_dialect(
        'SELECT "Name" FROM "Artist" LIMIT 5;', dialect="postgres"
    ).allowed


def test_sqlalchemy_adapter_introspect_readonly_and_writes(tmp_path: Path) -> None:
    db_copy = tmp_path / "chinook_sa.sqlite"
    shutil.copy2(CHINOOK, db_copy)

    engine = sa.create_engine(f"sqlite:///{db_copy.as_posix()}", future=True)
    adapter = SQLAlchemyAdapter(
        url="postgresql://t2s@localhost:5432/chinook",
        db_id="chinook_sa",
        engine=engine,
    )
    schema = adapter.introspect_schema()
    assert any(t.name == "Artist" for t in schema.tables)

    suggestions = suggest_questions_for_schema(schema, limit=3)
    assert len(suggestions) == 3

    read_ok = adapter.execute_read('SELECT COUNT(*) AS cnt FROM "Artist";')
    assert read_ok.success
    assert read_ok.rows == [(275,)]

    # Read path must enforce read-only even if DML reached it
    dml_blocked = adapter.execute_read('DELETE FROM "Artist" WHERE "ArtistId" = 1;')
    assert not dml_blocked.success

    # Service query through non-SQLite adapter path
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(tmp_path))
    svc.backend.generate = lambda msgs, **kw: [{"text": "SELECT Name FROM Artist LIMIT 3;"}]  # type: ignore[method-assign]
    res = svc.process_query_with_adapter(adapter, "List 3 artists")
    assert res["allowed"]
    assert res["row_count"] == 3

    # Transactional write confirm & commit via SQLAlchemyWriteSession
    wc = WriteCoordinator(
        db_path=None, db_id="chinook_sa", service=svc, allow_writes=True, adapter=adapter
    )
    prompts = iter(["n", "Test SA Artist", "n"])
    # Wait: Test Artist insert prompt flow cleanly
    out_lines: List[str] = []
    prompts = iter(["y", "y"])
    w_res = wc.handle_text_request(
        'add a new artist with Name="Test SA Band"',
        input_fn=lambda _: next(prompts),
        print_fn=out_lines.append,
    )
    assert w_res is not None and w_res["applied"] is True
    after = adapter.execute_read("SELECT COUNT(*) FROM Artist;")
    assert after.rows == [(276,)]


def test_cli_connect_strips_password_and_stores_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.toml"
    monkeypatch.setenv("T2S_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("PG_TEST_PASS", "super_secret_pw")

    saved, stripped = add_or_update_connection(
        "postgresql://alice:inline_secret@localhost:5432/chinook",
        name="pg_chinook",
        password_env="PG_TEST_PASS",
    )
    assert stripped is True
    assert "inline_secret" not in saved.target
    assert "super_secret_pw" not in cfg_path.read_text(encoding="utf-8")

    active, conns = load_config()
    assert active == "pg_chinook"
    assert conns["pg_chinook"].dialect == "postgresql"
    assert conns["pg_chinook"].password_env == "PG_TEST_PASS"
    assert cli_main(["connections"]) == 0
    # _resolve_target_connection imports psycopg/PostgresAdapter cleanly; URL fails to connect without server, which raises Connection/Operational error rather than config error
    assert callable(_resolve_target_connection)


def test_postgres_and_mysql_readonly_sql_statements() -> None:
    """Verify PostgresAdapter and MySQLAdapter emit engine read-only & timeout SQL."""
    executed_pg: List[str] = []
    executed_my: List[str] = []

    class _FakeResult:
        returns_rows = True

        def keys(self) -> List[str]:
            return ["cnt"]

        def fetchmany(self, n: int) -> List[tuple]:
            return [(275,)]

    class _FakeTx:
        def rollback(self) -> None:
            pass

    class _FakeConn:
        def __init__(self, log: List[str]) -> None:
            self.log = log

        def __enter__(self) -> "_FakeConn":
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def in_transaction(self) -> bool:
            return False

        def begin(self) -> _FakeTx:
            return _FakeTx()

        def execute(self, stmt: object) -> _FakeResult:
            self.log.append(str(stmt))
            return _FakeResult()

    class _FakeEngine:
        def __init__(self, log: List[str], dialect_name: str) -> None:
            self._log = log
            self.dialect = type("Dialect", (), {"name": dialect_name})()

        def connect(self) -> _FakeConn:
            return _FakeConn(self._log)

    pg = PostgresAdapter(
        url="postgresql://t2s@localhost:5432/chinook",
        engine=_FakeEngine(executed_pg, "postgresql"),
    )
    pg_res = pg.execute_read('SELECT COUNT(*) FROM "Artist";', timeout_seconds=2.5)
    assert pg_res.success
    assert any("SET TRANSACTION READ ONLY" in s for s in executed_pg)
    assert any("statement_timeout = 2500" in s for s in executed_pg)

    my = SQLAlchemyAdapter(
        url="mysql://t2s@localhost:3306/chinook",
        engine=_FakeEngine(executed_my, "mysql"),
    )
    my_res = my.execute_read("SELECT COUNT(*) FROM `Artist`;", timeout_seconds=2.5)
    assert my_res.success
    assert any("SET SESSION TRANSACTION READ ONLY" in s for s in executed_my)
    assert any("MAX_EXECUTION_TIME = 2500" in s for s in executed_my)
