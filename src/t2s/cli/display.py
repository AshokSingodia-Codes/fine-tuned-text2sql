"""Terminal formatting, aligned result paging, schema inspection, and plain-English errors."""

import sqlite3
from pathlib import Path
from typing import Any, Callable, List

from t2s.db.adapters.base import SchemaModel

DEFAULT_PAGE_SIZE = 25


def translate_block_reason(reason: str) -> str:
    """Translate internal validator jargon into plain English."""
    low = reason.lower()
    if (
        "root query type" in low
        or "forbidden statement/keyword" in low
        or any(kw in low for kw in ("insert", "update", "delete", "drop", "alter", "create"))
    ):
        return "That looks like a change to your data; use a write request (see /help)."
    if "comments" in low:
        return "SQL comments (-- or /* */) are blocked for safety."
    if "multiple sql statements" in low:
        return "Only one query can run at a time; multiple statements are not allowed."
    if "denied sensitive column" in low:
        return "Access to sensitive columns (such as passwords, tokens, or SSNs) is blocked."
    if "denied system/sensitive table" in low:
        return "Reading internal system catalog tables is restricted."
    if "exceeds max allowed joins" in low or "exceeds max total joins" in low:
        return "That query joins too many tables at once; try asking about fewer tables."
    if "not in the allowed functions" in low or "denied by policy" in low:
        return f"A restricted SQL function was requested ({reason})."
    if "empty sql" in low:
        return "No SQL query could be generated for that input; please rephrase your question."
    return reason


def format_friendly_block_reasons(reasons: List[str]) -> List[str]:
    """Deduplicate and translate validator block reasons into readable messages."""
    translated: List[str] = []
    for r in reasons:
        msg = translate_block_reason(r)
        if msg not in translated:
            translated.append(msg)
    return translated


def _format_cell(val: Any) -> str:
    if val is None:
        return "NULL"
    text = str(val).replace("\n", " ").replace("\r", "")
    if len(text) > 60:
        return text[:57] + "..."
    return text


def render_table(
    columns: List[str],
    rows: List[List[Any]],
    row_count: int,
    truncated: bool = False,
    page_size: int = DEFAULT_PAGE_SIZE,
    interactive_pager: bool = True,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> None:
    """Display aligned ASCII rows with paging beyond 25 rows and 100-row cap messaging."""
    if not columns:
        return

    formatted_rows = [[_format_cell(v) for v in row] for row in rows]
    col_widths = [
        max(len(str(c)), max((len(r[i]) for r in formatted_rows if i < len(r)), default=0))
        for i, c in enumerate(columns)
    ]

    sep = "  +" + "+".join("-" * (w + 2) for w in col_widths) + "+"
    header = "  | " + " | ".join(str(c).ljust(col_widths[i]) for i, c in enumerate(columns)) + " |"

    print_fn(f"\n  Results ({row_count} rows):")
    total = len(formatted_rows)
    if total == 0:
        print_fn(sep)
        print_fn(header)
        print_fn(sep)
        print_fn("  (0 rows returned)")
        return

    idx = 0
    while idx < total:
        end = min(idx + page_size, total)
        print_fn(sep)
        print_fn(header)
        print_fn(sep)
        for row in formatted_rows[idx:end]:
            cells = [
                (row[i] if i < len(row) else "").ljust(col_widths[i]) for i in range(len(columns))
            ]
            print_fn("  | " + " | ".join(cells) + " |")
        print_fn(sep)

        idx = end
        if idx < total and interactive_pager:
            try:
                resp = input_fn(
                    f"  -- More (showing {idx} of {total} rows) -- [Enter=next page, q=stop]: "
                ).strip()
            except (EOFError, KeyboardInterrupt):
                print_fn("")
                break
            if resp.lower() in ("q", "quit", "exit"):
                break
        elif idx < total and not interactive_pager:
            # Non-interactive output: keep printing remaining rows cleanly
            continue

    if truncated:
        print_fn("  Showing first 100 rows; add a filter or ask for a count.")


def render_schema_model(
    schema: SchemaModel,
    db_id: str,
    subtitle: str = "",
    print_fn: Callable[[str], None] = print,
) -> None:
    """Display tables, columns, row counts, and foreign keys from a SchemaModel."""
    header_suffix = f" ({subtitle})" if subtitle else f" ({schema.dialect})"
    print_fn(f"\n  Schema for [{db_id}]{header_suffix}")
    print_fn(f"  {'=' * 64}")
    for tbl in schema.tables:
        cnt = tbl.row_count if tbl.row_count is not None else "?"
        print_fn(f"\n  Table: {tbl.name}  ({cnt} rows)")
        for c in tbl.columns:
            ctype = c.data_type or "TEXT"
            pk = " [PK]" if c.primary_key else ""
            nn = " NOT NULL" if not c.nullable else ""
            print_fn(f"    - {c.name}: {ctype}{pk}{nn}")
        for fk in tbl.foreign_keys:
            print_fn(f"    FK: {fk.column} -> {fk.ref_table}({fk.ref_column})")
    print_fn("")


def render_schema_details(
    db_path: Path, db_id: str, print_fn: Callable[[str], None] = print
) -> None:
    """Display tables, columns, row counts, and foreign keys for a SQLite database."""
    size_kb = max(1, db_path.stat().st_size // 1024)
    print_fn(f"\n  Schema for [{db_id}] ({db_path.name}, {size_kb} KB)")
    print_fn(f"  {'=' * 64}")

    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        tables = [r[0] for r in cur.fetchall()]
        for tbl in tables:
            try:
                cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
                cnt = cur.fetchone()[0]
            except Exception:
                cnt = "?"

            cur.execute(f"PRAGMA table_info('{tbl}');")
            cols = cur.fetchall()
            cur.execute(f"PRAGMA foreign_key_list('{tbl}');")
            fks = cur.fetchall()

            print_fn(f"\n  Table: {tbl}  ({cnt} rows)")
            for c in cols:
                cname = c[1]
                ctype = c[2] or "TEXT"
                pk = " [PK]" if c[5] else ""
                nn = " NOT NULL" if c[3] else ""
                print_fn(f"    - {cname}: {ctype}{pk}{nn}")
            for fk in fks:
                if fk[3] and fk[2] and fk[4]:
                    print_fn(f"    FK: {fk[3]} -> {fk[2]}({fk[4]})")
    finally:
        conn.close()
    print_fn("")
