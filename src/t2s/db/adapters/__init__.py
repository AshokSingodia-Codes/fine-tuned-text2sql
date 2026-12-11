"""Database adapters package for SQLite, PostgreSQL, and MySQL."""

from t2s.db.adapters.base import (
    ColumnSchema,
    DatabaseAdapter,
    ForeignKeySchema,
    SchemaModel,
    TableSchemaModel,
    WriteSession,
)
from t2s.db.adapters.sql_transpile import (
    transpile_sqlite_to_dialect,
    validate_sql_for_dialect,
)
from t2s.db.adapters.sqlalchemy_adapter import MySQLAdapter, PostgresAdapter, SQLAlchemyAdapter
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter

__all__ = [
    "ColumnSchema",
    "DatabaseAdapter",
    "ForeignKeySchema",
    "MySQLAdapter",
    "PostgresAdapter",
    "SQLAlchemyAdapter",
    "SQLiteAdapter",
    "SchemaModel",
    "TableSchemaModel",
    "WriteSession",
    "transpile_sqlite_to_dialect",
    "validate_sql_for_dialect",
]
