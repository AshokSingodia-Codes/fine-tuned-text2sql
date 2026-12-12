"""Plain-English SQL explanation (via sqlglot AST) and lightweight EXPLAIN cost guard."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, List, Optional

import sqlglot
from sqlglot import exp


def explain_sql_plain_english(sql: str, dialect: str = "sqlite") -> str:
    """Summarize a SQL query in plain English (tables, joins, filters, grouping, limit)."""
    if not sql or not sql.strip():
        return ""
    sg_dialect = (
        "postgres" if dialect == "postgres" else "mysql" if dialect == "mysql" else "sqlite"
    )
    try:
        parsed = sqlglot.parse_one(sql, read=sg_dialect)
    except Exception:
        return "Runs a read-only SELECT query against the selected database."

    tables: List[str] = []
    for tbl in parsed.find_all(exp.Table):
        if tbl.name and tbl.name not in tables:
            tables.append(tbl.name)

    joins = [j.name for j in parsed.find_all(exp.Join)]
    where = parsed.find(exp.Where)
    group = parsed.find(exp.Group)
    order = parsed.find(exp.Order)
    limit = parsed.find(exp.Limit)

    parts: List[str] = []
    if tables:
        parts.append(f"Reads from {', '.join(tables)}")
    else:
        parts.append("Evaluates a read-only expression")

    if joins:
        parts.append(f"combining {len(joins)} joined table(s)")

    if where is not None:
        parts.append(f"filtered by ({where.this.sql(dialect=sg_dialect)})")

    if group is not None:
        grp_cols = ", ".join(e.sql(dialect=sg_dialect) for e in group.expressions)
        parts.append(f"grouped by {grp_cols}")

    if order is not None:
        ord_cols = ", ".join(e.sql(dialect=sg_dialect) for e in order.expressions)
        parts.append(f"sorted by {ord_cols}")

    if limit is not None and limit.expression is not None:
        parts.append(f"capped at {limit.expression.sql(dialect=sg_dialect)} rows")

    return "; ".join(parts) + "."


def extract_tables_used(sql: str, dialect: str = "sqlite") -> List[str]:
    """Extract unique table names referenced in a SQL query."""
    if not sql or not sql.strip():
        return []
    sg_dialect = (
        "postgres" if dialect == "postgres" else "mysql" if dialect == "mysql" else "sqlite"
    )
    try:
        parsed = sqlglot.parse_one(sql, read=sg_dialect)
    except Exception:
        return []
    tables: List[str] = []
    for tbl in parsed.find_all(exp.Table):
        if tbl.name and tbl.name not in tables:
            tables.append(tbl.name)
    return tables


def compute_answer_trust(
    question: str,
    sql: str,
    dialect: str = "sqlite",
    retried: bool = False,
    consensus_score: Optional[str] = None,
) -> dict[str, Any]:
    """Build restated question, tables used, and low-confidence cues for UI trust."""
    tables = extract_tables_used(sql, dialect=dialect)
    explanation = explain_sql_plain_english(sql, dialect=dialect)
    restated = (
        f'Question: "{question.strip()}" -> {explanation}'
        if explanation
        else f'Question: "{question.strip()}"'
    )
    reasons: List[str] = []
    if retried:
        reasons.append(
            "The initial SQL failed validation/execution and was automatically repaired."
        )
    if consensus_score and "/" in consensus_score:
        try:
            agreed_str, total_str = consensus_score.split("/", 1)
            if int(agreed_str.strip()) < int(total_str.strip()):
                reasons.append(f"Consensus vote disagreed ({consensus_score} candidates agreed).")
        except ValueError:
            pass
    return {
        "restated_question": restated,
        "tables_used": tables,
        "low_confidence": bool(reasons),
        "confidence_reason": " ".join(reasons) if reasons else None,
    }


def check_explain_cost_for_sqlite(db_path: Path, sql: str) -> Optional[str]:
    """Run EXPLAIN QUERY PLAN on SQLite and return a warning if multiple full scans occur."""
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
        finally:
            conn.close()
        details = " | ".join(str(r[-1]) for r in rows)
        scan_count = details.upper().count("SCAN ")
        if scan_count >= 2:
            return (
                "Cost warning: query performs multiple full table scans without an index; "
                "results may be slower on large tables."
            )
    except Exception:
        return None
    return None


def check_explain_cost_for_adapter(adapter: Any, sql: str) -> Optional[str]:
    """Run dialect-appropriate EXPLAIN on Postgres/MySQL/SQLite and return a heavy-query warning."""
    dialect = getattr(adapter, "dialect", "sqlite")
    if dialect == "sqlite" and hasattr(adapter, "db_path"):
        return check_explain_cost_for_sqlite(Path(adapter.db_path), sql)

    if not hasattr(adapter, "execute_read"):
        return None

    try:
        if dialect == "postgres":
            res = adapter.execute_read(f"EXPLAIN (FORMAT JSON) {sql}")
            if res.success and res.rows:
                raw_json = res.rows[0][0]
                plan_data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
                plan = plan_data[0]["Plan"]
                total_cost = float(plan.get("Total Cost", 0.0))
                plan_rows = int(plan.get("Plan Rows", 0))
                if total_cost > 10_000 or plan_rows > 50_000:
                    return (
                        f"Cost warning: estimated query cost={total_cost:.0f}, "
                        f"rows={plan_rows:,}; consider adding a narrower filter."
                    )
        elif dialect == "mysql":
            res = adapter.execute_read(f"EXPLAIN {sql}")
            if res.success and res.rows and res.columns:
                cols = [c.lower() for c in res.columns]
                rows_idx = cols.index("rows") if "rows" in cols else -1
                type_idx = cols.index("type") if "type" in cols else -1
                for r in res.rows:
                    est_rows = int(r[rows_idx]) if rows_idx >= 0 and r[rows_idx] is not None else 0
                    scan_type = str(r[type_idx]).upper() if type_idx >= 0 and r[type_idx] else ""
                    if scan_type == "ALL" and est_rows > 10_000:
                        return (
                            f"Cost warning: MySQL EXPLAIN shows a full table scan (~{est_rows:,} rows); "
                            "consider adding an indexed filter."
                        )
    except Exception:
        return None
    return None
