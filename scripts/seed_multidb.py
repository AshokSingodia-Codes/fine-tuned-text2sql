"""Seed PostgreSQL and/or MySQL databases from db/seeds/chinook.sqlite for testing."""

import argparse
import os
import sqlite3
from pathlib import Path
from typing import Any, List, Tuple


def _quote_ident(name: str, dialect: str) -> str:
    if dialect == "mysql":
        return f"`{name.replace('`', '``')}`"
    return f'"{name.replace(chr(34), chr(34) * 2)}"'


def _map_type(sqlite_type: str, dialect: str) -> str:
    up = (sqlite_type or "TEXT").upper()
    if "INT" in up:
        return "INTEGER"
    if any(k in up for k in ("NUMERIC", "DEC", "REAL", "FLOAT", "DOUBLE")):
        return "DOUBLE PRECISION" if dialect == "postgres" else "DOUBLE"
    if "DATETIME" in up or "TIMESTAMP" in up:
        return "TIMESTAMP" if dialect == "postgres" else "DATETIME"
    if "NVARCHAR" in up or "VARCHAR" in up:
        return (
            up.replace("NVARCHAR", "VARCHAR")
            if dialect == "postgres"
            else up.replace("NVARCHAR", "VARCHAR")
        )
    return "TEXT"


def _topological_table_order(tables: List[str], fk_deps: dict[str, set[str]]) -> List[str]:
    remaining = list(tables)
    ordered: List[str] = []
    seen: set[str] = set()
    while remaining:
        progressed = False
        for tbl in list(remaining):
            deps = fk_deps.get(tbl, set()) - {tbl}
            if deps.issubset(seen):
                ordered.append(tbl)
                seen.add(tbl)
                remaining.remove(tbl)
                progressed = True
        if not progressed:
            ordered.extend(remaining)
            break
    return ordered


def seed_target(sqlite_path: Path, target_url: str, dialect: str) -> int:
    """Copy Chinook tables and rows from SQLite into Postgres or MySQL."""
    from sqlalchemy import create_engine, text

    sconn = sqlite3.connect(f"file:{sqlite_path.resolve().as_posix()}?mode=ro", uri=True)
    sconn.row_factory = sqlite3.Row
    try:
        scur = sconn.cursor()
        scur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        tables = [r[0] for r in scur.fetchall()]
        meta: dict[str, Tuple[List[sqlite3.Row], List[sqlite3.Row]]] = {}
        fk_deps: dict[str, set[str]] = {}
        for tbl in tables:
            cols = scur.execute(f"PRAGMA table_info('{tbl}');").fetchall()
            fks = scur.execute(f"PRAGMA foreign_key_list('{tbl}');").fetchall()
            meta[tbl] = (cols, fks)
            fk_deps[tbl] = {fk[2] for fk in fks if fk[2]}

        ordered = _topological_table_order(tables, fk_deps)
        engine = create_engine(target_url, future=True)
        total_rows = 0

        with engine.begin() as conn:
            for tbl in reversed(ordered):
                q_tbl = _quote_ident(tbl, dialect)
                cascade = " CASCADE" if dialect == "postgres" else ""
                conn.execute(text(f"DROP TABLE IF EXISTS {q_tbl}{cascade};"))

            for tbl in ordered:
                cols, fks = meta[tbl]
                col_defs = []
                pks = []
                for c in cols:
                    cname = c["name"]
                    ctype = _map_type(c["type"], dialect)
                    nn = " NOT NULL" if c["notnull"] else ""
                    col_defs.append(f"{_quote_ident(cname, dialect)} {ctype}{nn}")
                    if c["pk"]:
                        pks.append((c["pk"], cname))
                if pks:
                    pk_cols = ", ".join(_quote_ident(name, dialect) for _, name in sorted(pks))
                    col_defs.append(f"PRIMARY KEY ({pk_cols})")
                for fk in fks:
                    col_defs.append(
                        f"FOREIGN KEY ({_quote_ident(fk['from'], dialect)}) "
                        f"REFERENCES {_quote_ident(fk['table'], dialect)}({_quote_ident(fk['to'], dialect)})"
                    )
                ddl = (
                    f"CREATE TABLE {_quote_ident(tbl, dialect)} (\n  "
                    + ",\n  ".join(col_defs)
                    + "\n);"
                )
                conn.execute(text(ddl))

                rows = scur.execute(f'SELECT * FROM "{tbl}";').fetchall()
                if rows:
                    col_names = [c["name"] for c in cols]
                    cols_sql = ", ".join(_quote_ident(c, dialect) for c in col_names)
                    phs = ", ".join(f":c{i}" for i in range(len(col_names)))
                    ins_sql = text(
                        f"INSERT INTO {_quote_ident(tbl, dialect)} ({cols_sql}) VALUES ({phs});"
                    )
                    payload: List[dict[str, Any]] = [
                        {f"c{i}": row[i] for i in range(len(col_names))} for row in rows
                    ]
                    conn.execute(ins_sql, payload)
                    total_rows += len(payload)
        return total_rows
    finally:
        sconn.close()


def main() -> int:
    """Seed PostgreSQL and MySQL test databases from chinook.sqlite."""
    parser = argparse.ArgumentParser(description="Seed Postgres/MySQL with Chinook.")
    parser.add_argument("--sqlite", default="db/seeds/chinook.sqlite")
    parser.add_argument("--pg-url", default=os.getenv("T2S_TEST_PG_URL", ""))
    parser.add_argument("--mysql-url", default=os.getenv("T2S_TEST_MYSQL_URL", ""))
    args = parser.parse_args()

    sqlite_path = Path(args.sqlite)
    if args.pg_url:
        pg_url = args.pg_url.replace("postgresql://", "postgresql+psycopg://", 1)
        n = seed_target(sqlite_path, pg_url, dialect="postgres")
        print(f"Seeded PostgreSQL with {n} rows from {sqlite_path}")
    if args.mysql_url:
        my_url = args.mysql_url.replace("mysql://", "mysql+pymysql://", 1)
        n = seed_target(sqlite_path, my_url, dialect="mysql")
        print(f"Seeded MySQL with {n} rows from {sqlite_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
