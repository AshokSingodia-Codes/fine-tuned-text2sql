"""Opt-in schema enrichment (FK hints, dialect notes, and local-only low-cardinality samples)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Optional

from t2s.db.adapters.base import SchemaModel


def build_schema_enrichment_notes(
    schema_model: Optional[SchemaModel] = None,
    sqlite_path: Optional[Path] = None,
    dialect: str = "sqlite",
    include_samples: bool = False,
    is_local_model: bool = True,
    max_distinct: int = 8,
) -> str:
    """Build SQL comment hints (FK relationships, dialect note, optional local-only samples)."""
    lines: List[str] = []

    if schema_model is not None:
        fk_hints: List[str] = []
        for tbl in schema_model.tables:
            for fk in tbl.foreign_keys:
                fk_hints.append(f"{tbl.name}.{fk.column} -> {fk.ref_table}.{fk.ref_column}")
        if fk_hints:
            lines.append("-- Foreign keys: " + "; ".join(fk_hints[:20]))

    if dialect in ("postgres", "mysql"):
        lines.append(
            f"-- Target dialect: {dialect} (use standard SQL; avoid SQLite-only functions)"
        )

    # Privacy guard: NEVER include sample values when model is external or flag is off
    if include_samples and is_local_model and sqlite_path is not None and sqlite_path.exists():
        conn = sqlite3.connect(f"file:{sqlite_path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            cur = conn.cursor()
            tbls = [
                r[0]
                for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            ]
            sample_notes: List[str] = []
            for tbl in tbls:
                cols = cur.execute(f"PRAGMA table_info('{tbl}');").fetchall()
                for c in cols:
                    cname = str(c[1])
                    ctype = str(c[2] or "").upper()
                    if (
                        any(k in ctype for k in ("TEXT", "CHAR", "VARCHAR"))
                        and "EMAIL" not in cname.upper()
                    ):
                        vals = [
                            r[0]
                            for r in cur.execute(
                                f'SELECT DISTINCT "{cname}" FROM "{tbl}" WHERE "{cname}" IS NOT NULL LIMIT {max_distinct + 1};'  # noqa: S608
                            ).fetchall()
                        ]
                        if 1 < len(vals) <= max_distinct:
                            quoted = ", ".join(repr(str(v)) for v in vals[:max_distinct])
                            sample_notes.append(f"{tbl}.{cname} IN ({quoted})")
            if sample_notes:
                lines.append("-- Low-cardinality values: " + "; ".join(sample_notes[:10]))
        finally:
            conn.close()

    return "\n".join(lines)


def enrich_schema_ddl(
    schema_ddl: str,
    schema_model: Optional[SchemaModel] = None,
    sqlite_path: Optional[Path] = None,
    dialect: str = "sqlite",
    include_samples: bool = False,
    is_local_model: bool = True,
) -> str:
    """Append opt-in enrichment comments to schema DDL without altering SYSTEM_PROMPT."""
    notes = build_schema_enrichment_notes(
        schema_model=schema_model,
        sqlite_path=sqlite_path,
        dialect=dialect,
        include_samples=include_samples,
        is_local_model=is_local_model,
    )
    if not notes:
        return schema_ddl
    return f"{schema_ddl.rstrip()}\n\n{notes}\n"
