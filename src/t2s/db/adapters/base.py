"""Abstract database adapter and dialect-neutral schema representation."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from t2s.safety.executor import ExecutionResult
from t2s.write.intent import ColumnMeta, TableSchema


@dataclass
class ColumnSchema:
    """Column metadata inside SchemaModel."""

    name: str
    data_type: str = "TEXT"
    nullable: bool = True
    primary_key: bool = False
    default_value: Any = None


@dataclass
class ForeignKeySchema:
    """Foreign key relationship inside SchemaModel."""

    column: str
    ref_table: str
    ref_column: str


@dataclass
class TableSchemaModel:
    """Table metadata across SQLite, PostgreSQL, and MySQL."""

    name: str
    columns: List[ColumnSchema] = field(default_factory=list)
    foreign_keys: List[ForeignKeySchema] = field(default_factory=list)
    unique_columns: List[str] = field(default_factory=list)
    row_count: Optional[int] = None


@dataclass
class SchemaModel:
    """Unified database schema model rendered into SQLite-style CREATE TABLE DDL."""

    tables: List[TableSchemaModel] = field(default_factory=list)
    dialect: str = "sqlite"

    def table_map(self) -> Dict[str, TableSchemaModel]:
        return {t.name: t for t in self.tables}

    def to_sqlite_ddl(self, include_tables: Optional[Set[str]] = None) -> str:
        """Render schema into the exact SQLite CREATE TABLE DDL format expected by the model."""
        ddl_blocks: List[str] = []
        for tbl in self.tables:
            if include_tables is not None and tbl.name not in include_tables:
                continue
            if not tbl.columns:
                continue
            col_lines: List[str] = []
            pk_cols: List[str] = []
            for col in tbl.columns:
                col_type = col.data_type or "TEXT"
                if col.primary_key:
                    pk_cols.append(col.name)
                col_lines.append(f"  {col.name} {col_type}")

            fk_lines = [
                f"  FOREIGN KEY ({fk.column}) REFERENCES {fk.ref_table}({fk.ref_column})"
                for fk in tbl.foreign_keys
            ]
            if pk_cols:
                col_lines.append(f"  PRIMARY KEY ({', '.join(pk_cols)})")
            col_lines.extend(fk_lines)
            ddl_blocks.append(f"CREATE TABLE {tbl.name} (\n" + ",\n".join(col_lines) + "\n);")
        return "\n\n".join(ddl_blocks)

    def to_write_schema(self) -> Dict[str, TableSchema]:
        """Convert SchemaModel into the Dict[str, TableSchema] expected by WriteCoordinator."""
        out: Dict[str, TableSchema] = {}
        for tbl in self.tables:
            cols = [
                ColumnMeta(
                    name=c.name,
                    data_type=c.data_type,
                    not_null=not c.nullable,
                    default_value=c.default_value,
                    is_pk=c.primary_key,
                )
                for c in tbl.columns
            ]
            fks = [(fk.column, fk.ref_table, fk.ref_column) for fk in tbl.foreign_keys]
            out[tbl.name] = TableSchema(
                name=tbl.name,
                columns=cols,
                foreign_keys=fks,
                unique_columns=list(tbl.unique_columns),
            )
        return out


class WriteSession(ABC):
    """Transactional read-write connection handle isolated from read-only execution."""

    @abstractmethod
    def execute(self, sql: str, params: Any = ()) -> Tuple[int, List[Dict[str, Any]], Any]:
        """Execute SQL inside the active transaction; return (rowcount, rows_as_dicts, lastrowid)."""

    @abstractmethod
    def query_dicts(self, sql: str, params: Any = ()) -> List[Dict[str, Any]]:
        """Run a preview SELECT inside the transaction and return list of dicts."""

    @abstractmethod
    def commit(self) -> None:
        """Commit active transaction."""

    @abstractmethod
    def rollback(self) -> None:
        """Roll back active transaction."""

    @abstractmethod
    def close(self) -> None:
        """Close underlying session/connection."""


class DatabaseAdapter(ABC):
    """Dialect-agnostic interface for SQLite, PostgreSQL, and MySQL."""

    @property
    @abstractmethod
    def dialect(self) -> str:
        """Return target SQL dialect ('sqlite', 'postgres', 'mysql')."""

    @property
    @abstractmethod
    def db_id(self) -> str:
        """Return logical identifier for display/logging."""

    @abstractmethod
    def introspect_schema(self) -> SchemaModel:
        """Inspect live database tables, columns, primary keys, and foreign keys."""

    @abstractmethod
    def render_sqlite_ddl(self, question: Optional[str] = None) -> Tuple[str, List[str]]:
        """Return (sqlite_ddl, dropped_tables) applying pruning only when token budget is exceeded."""

    @abstractmethod
    def execute_read(
        self,
        sql: str,
        timeout_seconds: float = 3.0,
        max_rows: int = 100,
    ) -> ExecutionResult:
        """Execute a validated read-only query cleanly on this engine."""

    @abstractmethod
    def begin_write(self) -> WriteSession:
        """Open a transactional read-write session for confirmed writes."""
