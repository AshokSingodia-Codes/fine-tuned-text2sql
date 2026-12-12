"""Sensitive column filtering (schema redaction) and SQL column-access guard."""

from __future__ import annotations

import os
import re
from typing import Iterable, List, Optional, Set

import sqlglot
from sqlglot import exp

DEFAULT_SENSITIVE_PATTERNS = (
    "password",
    "passwd",
    "password_hash",
    "secret",
    "api_key",
    "access_token",
    "refresh_token",
    "token",
    "ssn",
    "credit_card",
    "cvv",
)


def get_sensitive_column_names(extra: Optional[Iterable[str]] = None) -> Set[str]:
    """Return lowercase sensitive column names/tokens from defaults, env, and connection tags."""
    names: Set[str] = set(DEFAULT_SENSITIVE_PATTERNS)
    env_raw = os.getenv("SENSITIVE_COLUMNS", "").strip()
    if env_raw:
        for item in env_raw.split(","):
            if item.strip():
                names.add(item.strip().lower())
    if extra:
        for item in extra:
            if item and str(item).strip():
                names.add(str(item).strip().lower())
    return names


def is_sensitive_column(col_name: str, sensitive_names: Set[str]) -> bool:
    """Return True if column name matches an explicit sensitive column or sensitive token."""
    low = (col_name or "").strip().lower()
    if not low:
        return False
    if low in sensitive_names:
        return True
    tokens = set(re.split(r"[^a-z0-9]+", low))
    return any(s in tokens for s in sensitive_names)


def strip_sensitive_columns_from_ddl(
    schema_ddl: str,
    extra_sensitive: Optional[Iterable[str]] = None,
) -> str:
    """Remove sensitive column lines from CREATE TABLE DDL before sending to any model."""
    sensitive = get_sensitive_column_names(extra_sensitive)
    out_lines: List[str] = []
    for line in schema_ddl.splitlines():
        stripped = line.strip()
        # Match column definitions inside CREATE TABLE: `"col_name" TYPE` or `col_name TYPE`
        m = re.match(r'^["`]?([a-zA-Z_][a-zA-Z0-9_]*)["`]?\s+[A-Za-z]', stripped)
        if m and not stripped.upper().startswith(
            ("CREATE ", "PRIMARY ", "FOREIGN ", "UNIQUE ", "CONSTRAINT ")
        ):
            col_name = m.group(1)
            if is_sensitive_column(col_name, sensitive):
                continue
        out_lines.append(line)
    # Clean trailing comma before closing ');' if the last column was stripped
    joined = "\n".join(out_lines)
    joined = re.sub(r",\s*\n\s*\);", "\n);", joined)
    return joined


def find_sensitive_columns_in_sql(
    sql: str,
    dialect: str = "sqlite",
    extra_sensitive: Optional[Iterable[str]] = None,
) -> List[str]:
    """Return any sensitive column names referenced in a SQL query."""
    if not sql or not sql.strip():
        return []
    sensitive = get_sensitive_column_names(extra_sensitive)
    sg_dialect = (
        "postgres" if dialect == "postgres" else "mysql" if dialect == "mysql" else "sqlite"
    )
    try:
        parsed = sqlglot.parse_one(sql, read=sg_dialect)
    except Exception:
        return []
    hits: List[str] = []
    for col in parsed.find_all(exp.Column):
        if col.name and is_sensitive_column(col.name, sensitive):
            if col.name not in hits:
                hits.append(col.name)
    return hits
