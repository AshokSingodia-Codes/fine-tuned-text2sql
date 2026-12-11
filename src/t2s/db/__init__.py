"""Database connection, file resolution, and dialect adapters."""

from t2s.db.resolve import (
    SUPPORTED_SQLITE_EXTENSIONS,
    DatabaseError,
    ResolvedDb,
    discover_sqlite_databases,
    resolve_database,
    verify_sqlite_file,
)

__all__ = [
    "DatabaseError",
    "ResolvedDb",
    "SUPPORTED_SQLITE_EXTENSIONS",
    "discover_sqlite_databases",
    "resolve_database",
    "verify_sqlite_file",
]
