"""Template-based example question generator from live database schema (no LLM)."""

import sqlite3
from pathlib import Path
from typing import List, Tuple

from t2s.db.adapters.base import SchemaModel


def _suggest_from_details(
    details: List[Tuple[str, List[Tuple[str, str]], List[Tuple[str, str]]]],
    limit: int = 3,
) -> List[str]:
    if not details:
        return ["How many tables are in the database?"]

    suggestions: List[str] = []
    t0, _, _ = details[0]
    suggestions.append(f"How many records are in {t0}?")

    numeric_candidate = None
    text_candidate = None
    for tbl, cols, _ in details:
        for col_name, col_type in cols:
            lower_c = col_name.lower()
            if (
                numeric_candidate is None
                and not lower_c.endswith("id")
                and any(k in col_type for k in ("INT", "REAL", "NUM", "DEC", "FLOAT"))
            ):
                numeric_candidate = (tbl, col_name)
            if text_candidate is None and any(
                k in lower_c for k in ("name", "title", "country", "city", "category", "type")
            ):
                text_candidate = (tbl, col_name)

    if numeric_candidate:
        tbl, col = numeric_candidate
        suggestions.append(f"What are the top 5 rows in {tbl} ordered by {col}?")
    elif text_candidate:
        tbl, col = text_candidate
        suggestions.append(f"List all distinct {col} values in {tbl}.")

    fk_candidate = None
    for tbl, _, fks in details:
        if fks:
            fk_candidate = (tbl, fks[0][1])
            break

    if fk_candidate:
        child_tbl, parent_tbl = fk_candidate
        suggestions.append(f"How many {child_tbl} records are there for each {parent_tbl}?")
    elif text_candidate and len(suggestions) < limit:
        tbl, col = text_candidate
        suggestions.append(f"Show sample {col} entries from {tbl}.")
    elif len(details) > 1:
        suggestions.append(f"Show the first 10 rows from {details[1][0]}.")

    return suggestions[:limit]


def suggest_questions_for_schema(schema: SchemaModel, limit: int = 3) -> List[str]:
    """Generate up to `limit` starter questions from an introspected SchemaModel."""
    details = [
        (
            t.name,
            [(c.name, c.data_type.upper()) for c in t.columns],
            [(fk.column, fk.ref_table) for fk in t.foreign_keys],
        )
        for t in schema.tables
    ]
    return _suggest_from_details(details, limit=limit)


def _inspect_tables(
    db_path: Path,
) -> List[Tuple[str, List[Tuple[str, str]], List[Tuple[str, str]]]]:
    """Return list of (table_name, [(col, type)], [(from_col, ref_table)]) for a SQLite DB."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        table_names = [row[0] for row in cur.fetchall()]
        details = []
        for tbl in table_names:
            cur.execute(f"PRAGMA table_info('{tbl}');")
            cols = [(r[1], (r[2] or "TEXT").upper()) for r in cur.fetchall()]
            cur.execute(f"PRAGMA foreign_key_list('{tbl}');")
            fks = [(r[3], r[2]) for r in cur.fetchall() if r[3] and r[2]]
            details.append((tbl, cols, fks))
        return details
    finally:
        conn.close()


def suggest_questions_for_sqlite(db_path: Path, limit: int = 3) -> List[str]:
    """Generate up to `limit` starter natural-language questions from schema metadata."""
    try:
        details = _inspect_tables(db_path)
    except Exception:
        return ["How many rows are in the database?"]
    return _suggest_from_details(details, limit=limit)
