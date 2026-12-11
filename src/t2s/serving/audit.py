"""Audit logger for recording text-to-SQL API requests and safety verdicts."""

import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Optional

from t2s.db.adapters.sqlalchemy_adapter import scrub_dsn_credentials


def sanitize_audit_text(text: str) -> str:
    """Redact DSNs, bearer tokens, and sk- keys before writing audit records."""
    if not text:
        return ""
    cleaned = scrub_dsn_credentials(text)
    cleaned = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}", "sk-[REDACTED]", cleaned)
    cleaned = re.sub(r"(Bearer\s+)[A-Za-z0-9._-]+", r"\1[REDACTED]", cleaned, flags=re.IGNORECASE)
    return cleaned


class AuditLogger:
    def __init__(self, db_path: Optional[str] = None, jsonl_path: Optional[str] = None) -> None:
        target_path = db_path or os.getenv("AUDIT_DB_PATH", "reports/audit_log.db")
        self.db_path = Path(target_path)
        target_jsonl = jsonl_path or os.getenv("AUDIT_JSONL_PATH", "reports/audit_events.jsonl")
        self.jsonl_path = Path(target_jsonl)
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()
        except (PermissionError, OSError):
            # Fallback for read-only containers / Hugging Face Spaces
            fallback_dir = Path("/tmp") if Path("/tmp").exists() else Path.home()
            self.db_path = fallback_dir / "audit_log.db"
            self.jsonl_path = fallback_dir / "audit_events.jsonl"
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()

        self._jsonl_logger = self._build_jsonl_logger(self.jsonl_path)

    def _build_jsonl_logger(self, path: Path) -> logging.Logger:
        lg = logging.getLogger(f"t2s.audit.{abs(hash(str(path)))}")
        lg.setLevel(logging.INFO)
        lg.propagate = False
        if not lg.handlers:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                handler = RotatingFileHandler(
                    path,
                    maxBytes=5 * 1024 * 1024,
                    backupCount=5,
                    encoding="utf-8",
                )
                handler.setFormatter(logging.Formatter("%(message)s"))
                lg.addHandler(handler)
            except (PermissionError, OSError):
                pass
        return lg

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                request_id TEXT PRIMARY KEY,
                timestamp REAL,
                api_key_hash TEXT,
                db_id TEXT,
                question TEXT,
                generated_sql TEXT,
                allowed INTEGER,
                reasons TEXT,
                row_count INTEGER,
                retried INTEGER,
                execution_time_ms REAL,
                model_version TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS user_feedback (
                request_id TEXT PRIMARY KEY,
                timestamp REAL,
                rating INTEGER,
                comment TEXT
            );
            """
        )
        conn.commit()
        conn.close()

    def log_query(
        self,
        request_id: str,
        api_key: str,
        db_id: str,
        question: str,
        generated_sql: str,
        allowed: bool,
        reasons: list,
        row_count: int,
        retried: bool,
        execution_time_ms: float,
        model_version: str = "Qwen2.5-Coder-3B-QLoRA",
    ) -> None:
        api_key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        # Redaction: scrub DSNs/tokens and truncate question to prevent credential leakage in logs
        cleaned_q = sanitize_audit_text(question)
        sanitized_question = (cleaned_q[:97] + "...") if len(cleaned_q) > 100 else cleaned_q
        sanitized_sql = sanitize_audit_text(generated_sql)
        now_ts = time.time()
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO audit_logs (
                request_id, timestamp, api_key_hash, db_id, question,
                generated_sql, allowed, reasons, row_count, retried,
                execution_time_ms, model_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                request_id,
                now_ts,
                api_key_hash,
                db_id,
                sanitized_question,
                sanitized_sql,
                1 if allowed else 0,
                json.dumps(reasons),
                row_count,
                1 if retried else 0,
                execution_time_ms,
                model_version,
            ),
        )
        conn.commit()
        conn.close()
        self._jsonl_logger.info(
            json.dumps(
                {
                    "event": "query",
                    "request_id": request_id,
                    "timestamp": now_ts,
                    "api_key_hash": api_key_hash,
                    "db_id": db_id,
                    "allowed": allowed,
                    "row_count": row_count,
                    "retried": retried,
                    "execution_time_ms": execution_time_ms,
                }
            )
        )

    def log_feedback(self, request_id: str, rating: int, comment: Optional[str] = None) -> None:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO user_feedback (request_id, timestamp, rating, comment)
            VALUES (?, ?, ?, ?);
            """,
            (request_id, time.time(), rating, comment or ""),
        )
        conn.commit()
        conn.close()


default_audit_logger = AuditLogger()
