"""SQLite DatabaseAdapter wrapping existing schema DDL, read-only executor, and write session."""

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from t2s.data.schema import get_sqlite_schema_ddl
from t2s.db.adapters.base import (
    ColumnSchema,
    DatabaseAdapter,
    ForeignKeySchema,
    SchemaModel,
    TableSchemaModel,
    WriteSession,
)
from t2s.db.pruning import DEFAULT_SCHEMA_TOKEN_BUDGET, estimate_tokens, prune_schema_ddl
from t2s.safety.executor import ExecutionResult, SafeSQLExecutor
from t2s.safety.policy import SafetyPolicy


class SQLiteWriteSession(WriteSession):
    """Transactional read-write SQLite session."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("BEGIN")

    def execute(self, sql: str, params: Any = ()) -> Tuple[int, List[Dict[str, Any]], Any]:
        cur = self.conn.execute(sql, params)
        affected = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 1
        return affected, [], cur.lastrowid

    def query_dicts(self, sql: str, params: Any = ()) -> List[Dict[str, Any]]:
        cur = self.conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def close(self) -> None:
        self.conn.close()


class SQLiteAdapter(DatabaseAdapter):
    """DatabaseAdapter implementation for SQLite files."""

    def __init__(
        self,
        db_path: Path,
        db_id: Optional[str] = None,
        policy: Optional[SafetyPolicy] = None,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self._db_id = db_id or self.db_path.stem
        self.policy = policy or SafetyPolicy.load()
        self._executor = SafeSQLExecutor(
            timeout_seconds=self.policy.timeout_seconds,
            max_rows=self.policy.max_row_limit,
            policy=self.policy,
        )

    @property
    def dialect(self) -> str:
        return "sqlite"

    @property
    def db_id(self) -> str:
        return self._db_id

    def introspect_schema(self) -> SchemaModel:
        conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
            )
            table_names = [r[0] for r in cur.fetchall()]
            tables: List[TableSchemaModel] = []
            for tbl in table_names:
                cur.execute(f"PRAGMA table_info('{tbl}');")
                col_rows = cur.fetchall()
                if not col_rows:
                    continue
                cols = [
                    ColumnSchema(
                        name=r[1],
                        data_type=r[2] if r[2] else "TEXT",
                        nullable=not bool(r[3]),
                        primary_key=bool(r[5]),
                        default_value=r[4],
                    )
                    for r in col_rows
                ]
                cur.execute(f"PRAGMA foreign_key_list('{tbl}');")
                fks = [
                    ForeignKeySchema(column=fk[3], ref_table=fk[2], ref_column=fk[4])
                    for fk in cur.fetchall()
                    if fk[3] and fk[2] and fk[4]
                ]
                unique_cols: List[str] = []
                cur.execute(f"PRAGMA index_list('{tbl}');")
                for idx_row in cur.fetchall():
                    if idx_row[2]:
                        cur.execute(f"PRAGMA index_info('{idx_row[1]}');")
                        idx_cols = [ir[2] for ir in cur.fetchall() if ir[2]]
                        if len(idx_cols) == 1:
                            unique_cols.append(idx_cols[0])
                try:
                    cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
                    rc = int(cur.fetchone()[0])
                except Exception:
                    rc = None
                tables.append(
                    TableSchemaModel(
                        name=tbl,
                        columns=cols,
                        foreign_keys=fks,
                        unique_columns=unique_cols,
                        row_count=rc,
                    )
                )
            return SchemaModel(tables=tables, dialect="sqlite")
        finally:
            conn.close()

    def render_sqlite_ddl(
        self,
        question: Optional[str] = None,
        include_sample_rows: bool = False,
    ) -> Tuple[str, List[str]]:
        # Preserve byte-identical DDL output for normal schemas
        exact_ddl = get_sqlite_schema_ddl(
            str(self.db_path), include_sample_rows=include_sample_rows
        )
        if not question or estimate_tokens(exact_ddl) <= DEFAULT_SCHEMA_TOKEN_BUDGET:
            return exact_ddl, []
        schema_model = self.introspect_schema()
        return prune_schema_ddl(schema_model, question=question)

    def execute_read(
        self,
        sql: str,
        timeout_seconds: float = 3.0,
        max_rows: int = 100,
    ) -> ExecutionResult:
        executor = SafeSQLExecutor(
            timeout_seconds=timeout_seconds,
            max_rows=max_rows,
            policy=self.policy,
        )
        return executor.execute_read_only(str(self.db_path), sql)

    def begin_write(self) -> WriteSession:
        return SQLiteWriteSession(self.db_path)
