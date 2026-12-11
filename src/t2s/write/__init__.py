"""Isolated read-write operations package (disabled unless --allow-writes is set)."""

from t2s.write.audit import WriteAuditLogger
from t2s.write.backup import create_backup_snapshot, list_backups, restore_latest_snapshot
from t2s.write.intent import WriteIntent, classify_write_intent, inspect_sqlite_schema
from t2s.write.planner import (
    WritePlan,
    WriteValidationError,
    build_parameterized_sql,
    translate_db_error,
    validate_write_sql,
)

__all__ = [
    "WriteAuditLogger",
    "WriteIntent",
    "WritePlan",
    "WriteValidationError",
    "build_parameterized_sql",
    "classify_write_intent",
    "create_backup_snapshot",
    "inspect_sqlite_schema",
    "list_backups",
    "restore_latest_snapshot",
    "translate_db_error",
    "validate_write_sql",
]
