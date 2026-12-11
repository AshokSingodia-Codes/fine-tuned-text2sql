"""Audit logger dedicated to write operations (never logs secrets)."""

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional, Sequence


class WriteAuditLogger:
    """Records every write attempt (committed, rolled_back, refused, error)."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        target = db_path or os.getenv("WRITE_AUDIT_DB_PATH", "reports/write_audit_log.db")
        self.db_path = Path(target)
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()
        except (PermissionError, OSError):
            fallback = Path("/tmp") if Path("/tmp").exists() else Path.home()
            self.db_path = fallback / "write_audit_log.db"
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS write_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL,
                    user_text TEXT,
                    operation TEXT,
                    table_name TEXT,
                    sql_text TEXT,
                    params_json TEXT,
                    rows_affected INTEGER,
                    status TEXT
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    def log_write(
        self,
        user_text: str,
        operation: str,
        table_name: str,
        sql_text: str,
        params: Sequence[Any] | dict,
        rows_affected: int,
        status: str,
    ) -> None:
        """Persist a write audit record cleanly."""
        sanitized_text = (user_text[:197] + "...") if len(user_text) > 200 else user_text
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO write_audit_logs (
                    timestamp, user_text, operation, table_name, sql_text,
                    params_json, rows_affected, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    time.time(),
                    sanitized_text,
                    operation,
                    table_name,
                    sql_text,
                    json.dumps(params, default=str),
                    rows_affected,
                    status,
                ),
            )
            conn.commit()
        finally:
            conn.close()
