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


def _normalize_sa_url(raw_url: str) -> str:
    """Normalize postgresql:// or mysql:// URL to explicit psycopg/pymysql SQLAlchemy driver."""
    url = raw_url.strip()
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url[len("mysql://") :]
    return url


def split_sql_statements(sql_text: str) -> List[str]:
    """Split SQL text into statements on ';', ignoring '--' comments and '$$' blocks."""
    cleaned_lines = [line for line in sql_text.splitlines() if not line.lstrip().startswith("--")]
    cleaned = "\n".join(cleaned_lines)
    stmts: List[str] = []
    buf: List[str] = []
    in_dollar = False
    i = 0
    while i < len(cleaned):
        if cleaned[i : i + 2] == "$$":
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = cleaned[i]
        if ch == ";" and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf.clear()
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def apply_readonly_role(
    target_url: str,
    dialect: str,
    ro_password: str,
    target_db: str = "chinook",
    sql_dir: Path = Path("deploy/sql"),
) -> int:
    """Apply the dialect's read-only role SQL template with placeholder substitution."""
    from sqlalchemy import create_engine, text

    filename = "readonly_role_postgres.sql" if dialect == "postgres" else "readonly_role_mysql.sql"
    template_path = sql_dir / filename
    raw_sql = template_path.read_text(encoding="utf-8")
    rendered = raw_sql.replace("<CHANGE_ME_STRONG_PASSWORD>", ro_password).replace(
        "<TARGET_DB>", target_db
    )
    stmts = split_sql_statements(rendered)
    engine = create_engine(_normalize_sa_url(target_url), future=True)
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))
    return len(stmts)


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
        engine = create_engine(_normalize_sa_url(target_url), future=True)
        total_rows = 0

        with engine.begin() as conn:
            if dialect == "mysql":
                conn.execute(text("SET FOREIGN_KEY_CHECKS = 0;"))
            for tbl in reversed(ordered):
                q_tbl = _quote_ident(tbl, dialect)
                cascade = " CASCADE" if dialect == "postgres" else ""
                conn.execute(text(f"DROP TABLE IF EXISTS {q_tbl}{cascade};"))
            if dialect == "mysql":
                conn.execute(text("SET FOREIGN_KEY_CHECKS = 1;"))

            for tbl in ordered:
                cols, fks = meta[tbl]
                pk_cols_meta = [c for c in cols if c["pk"]]
                auto_pk = (
                    pk_cols_meta[0]["name"]
                    if len(pk_cols_meta) == 1 and "INT" in (pk_cols_meta[0]["type"] or "").upper()
                    else None
                )
                col_defs = []
                pks = []
                for c in cols:
                    cname = c["name"]
                    ctype = _map_type(c["type"], dialect)
                    nn = " NOT NULL" if c["notnull"] else ""
                    if cname == auto_pk and dialect == "postgres":
                        col_defs.append(
                            f"{_quote_ident(cname, dialect)} {ctype} GENERATED BY DEFAULT AS IDENTITY NOT NULL"
                        )
                    elif cname == auto_pk and dialect == "mysql":
                        col_defs.append(
                            f"{_quote_ident(cname, dialect)} {ctype} NOT NULL AUTO_INCREMENT"
                        )
                    else:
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
                    if auto_pk and dialect == "postgres":
                        q_tbl = _quote_ident(tbl, dialect)
                        q_pk = _quote_ident(auto_pk, dialect)
                        conn.execute(
                            text(
                                f"SELECT setval(pg_get_serial_sequence(:tbl_reg, :col_name), "
                                f"COALESCE((SELECT MAX({q_pk}) FROM {q_tbl}), 1), true);"
                            ),
                            {"tbl_reg": q_tbl, "col_name": auto_pk},
                        )
        return total_rows
    finally:
        sconn.close()


def main() -> int:
    """Seed PostgreSQL and MySQL test databases from chinook.sqlite."""
    parser = argparse.ArgumentParser(description="Seed Postgres/MySQL with Chinook.")
    parser.add_argument("--sqlite", default="db/seeds/chinook.sqlite")
    parser.add_argument("--pg-url", default=os.getenv("T2S_TEST_PG_URL", ""))
    parser.add_argument("--mysql-url", default=os.getenv("T2S_TEST_MYSQL_URL", ""))
    parser.add_argument("--mysql-admin-url", default=os.getenv("T2S_TEST_MYSQL_ADMIN_URL", ""))
    parser.add_argument("--apply-ro-roles", action="store_true")
    parser.add_argument(
        "--ro-password",
        default=os.getenv("T2S_TEST_RO_PASSWORD", "t2s_ro_test_password"),
    )
    args = parser.parse_args()

    sqlite_path = Path(args.sqlite)
    if args.pg_url:
        n = seed_target(sqlite_path, args.pg_url, dialect="postgres")
        print(f"Seeded PostgreSQL with {n} rows from {sqlite_path}")
        if args.apply_ro_roles:
            scnt = apply_readonly_role(args.pg_url, "postgres", args.ro_password)
            print(f"Applied PostgreSQL read-only role ({scnt} statements).")
    if args.mysql_url:
        n = seed_target(sqlite_path, args.mysql_url, dialect="mysql")
        print(f"Seeded MySQL with {n} rows from {sqlite_path}")
        if args.apply_ro_roles:
            admin_url = args.mysql_admin_url or args.mysql_url
            scnt = apply_readonly_role(admin_url, "mysql", args.ro_password)
            print(f"Applied MySQL read-only role ({scnt} statements).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
