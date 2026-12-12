"""Evaluate multi-DB accuracy & transpilation/validation across SQLite, PostgreSQL, and MySQL."""

import argparse
import json
import os
import random
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from t2s.db.adapters.sql_transpile import transpile_sqlite_to_dialect, validate_sql_for_dialect
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
from t2s.serving.service import Text2SQLService


def _git_commit() -> str:
    try:
        return (
            subprocess.check_output(["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL)
            .decode()
            .strip()
        )
    except Exception:
        return "unknown"


def _normalize_rows(rows: List[Any]) -> List[tuple]:
    def _norm(v: Any) -> str:
        if isinstance(v, Decimal):
            if v == v.to_integral_value():
                return str(int(v))
            return f"{float(v):.4f}"
        if isinstance(v, float):
            if v.is_integer():
                return str(int(v))
            return f"{v:.4f}"
        return str(v)

    return sorted(tuple(_norm(c) for c in r) for r in rows)


def _execute_gold_sqlite(db_path: Path, sql: str) -> List[tuple]:
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def main() -> int:
    """Run 40-question Chinook multi-DB evaluation and write results/multidb_*.json."""
    parser = argparse.ArgumentParser(
        description="Evaluate 40 Chinook questions across SQLite/Postgres/MySQL."
    )
    parser.add_argument("--dataset", default="tests/data/multidb_chinook_40.json")
    parser.add_argument("--db", default="db/seeds/chinook.sqlite")
    parser.add_argument(
        "--backend",
        default="llama_cpp",
        choices=["auto", "llama_cpp", "openai_compat", "mock"],
    )
    parser.add_argument("--model", default=None)
    parser.add_argument("--pg-url", default=os.getenv("T2S_TEST_PG_URL", ""))
    parser.add_argument("--mysql-url", default=os.getenv("T2S_TEST_MYSQL_URL", ""))
    parser.add_argument("--out-prefix", default="multidb")
    parser.add_argument("--enrich-schema", action="store_true")
    parser.add_argument("--include-samples", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.enrich_schema:
        os.environ["T2S_ENRICH_SCHEMA"] = "true"

    random.seed(args.seed)
    items = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    db_path = Path(args.db).resolve()
    sqlite_adapter = SQLiteAdapter(db_path, db_id="chinook")
    schema_model = sqlite_adapter.introspect_schema()

    pg_adapter = None
    mysql_adapter = None
    if args.pg_url:
        from t2s.db.adapters.sqlalchemy_adapter import PostgresAdapter

        pg_adapter = PostgresAdapter(url=args.pg_url, db_id="chinook")
    if args.mysql_url:
        from t2s.db.adapters.sqlalchemy_adapter import MySQLAdapter

        mysql_adapter = MySQLAdapter(url=args.mysql_url, db_id="chinook")

    svc = Text2SQLService(
        backend_name=args.backend,
        model_path=args.model,
        db_base_dir=str(db_path.parent),
    )
    svc.db_registry.register_db_file(str(db_path), db_id="chinook")

    sqlite_ex_correct = 0
    pg_transpile_valid = 0
    mysql_transpile_valid = 0
    pg_ex_correct = 0
    mysql_ex_correct = 0
    details: List[Dict[str, Any]] = []

    t0 = time.perf_counter()
    for item in items:
        q = item["question"]
        gold_sql = item["gold_sql"]
        gold_rows = _normalize_rows(_execute_gold_sqlite(db_path, gold_sql))

        res = svc.process_query(
            db_id="chinook", question=q, include_sample_rows=args.include_samples
        )
        pred_sql = res.get("sql", "")
        pred_rows = _normalize_rows(res.get("rows", [])) if res.get("allowed") else []
        sqlite_ok = bool(res.get("allowed")) and pred_rows == gold_rows
        if sqlite_ok:
            sqlite_ex_correct += 1

        pg_sql = ""
        pg_valid = False
        pg_exec_ok: Optional[bool] = None
        pg_error: Optional[str] = None
        mysql_sql = ""
        mysql_valid = False
        mysql_exec_ok: Optional[bool] = None
        mysql_error: Optional[str] = None

        if pred_sql:
            try:
                pg_sql = transpile_sqlite_to_dialect(pred_sql, "postgres", schema=schema_model)
                pg_valid = validate_sql_for_dialect(pg_sql, "postgres").allowed
                if pg_valid:
                    pg_transpile_valid += 1
            except Exception as exc:
                pg_valid = False
                pg_error = f"transpile_error: {exc}"

            try:
                mysql_sql = transpile_sqlite_to_dialect(pred_sql, "mysql", schema=schema_model)
                mysql_valid = validate_sql_for_dialect(mysql_sql, "mysql").allowed
                if mysql_valid:
                    mysql_transpile_valid += 1
            except Exception as exc:
                mysql_valid = False
                mysql_error = f"transpile_error: {exc}"

            if pg_adapter is not None and pg_valid:
                exec_pg = pg_adapter.execute_read(pg_sql)
                pg_exec_ok = exec_pg.success and _normalize_rows(exec_pg.rows) == gold_rows
                if not exec_pg.success:
                    pg_error = exec_pg.error
                if pg_exec_ok:
                    pg_ex_correct += 1

            if mysql_adapter is not None and mysql_valid:
                exec_my = mysql_adapter.execute_read(mysql_sql)
                mysql_exec_ok = exec_my.success and _normalize_rows(exec_my.rows) == gold_rows
                if not exec_my.success:
                    mysql_error = exec_my.error
                if mysql_exec_ok:
                    mysql_ex_correct += 1

        details.append(
            {
                "id": item["id"],
                "question": q,
                "sqlite_ok": sqlite_ok,
                "pred_sql": pred_sql,
                "pg_valid": pg_valid,
                "pg_sql": pg_sql,
                "pg_exec_ok": pg_exec_ok,
                "pg_error": pg_error,
                "mysql_valid": mysql_valid,
                "mysql_sql": mysql_sql,
                "mysql_exec_ok": mysql_exec_ok,
                "mysql_error": mysql_error,
            }
        )

    total = len(items)
    elapsed_s = round(time.perf_counter() - t0, 2)
    now = datetime.now(timezone.utc)
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    payload = {
        "script": "scripts/eval_multidb.py",
        "git_commit": _git_commit(),
        "model": getattr(svc.backend, "model_path", None) or svc.backend_name,
        "backend": svc.backend_name,
        "dataset": args.dataset,
        "dataset_split": Path(args.dataset).stem,
        "seed": args.seed,
        "date": now.isoformat(),
        "total": total,
        "elapsed_seconds": elapsed_s,
        "sqlite": {
            "execution_correct": sqlite_ex_correct,
            "execution_accuracy_pct": round(100.0 * sqlite_ex_correct / total, 2),
        },
        "postgres": {
            "transpile_and_ast_valid": pg_transpile_valid,
            "transpile_valid_pct": round(100.0 * pg_transpile_valid / total, 2),
            "live_execution_tested": pg_adapter is not None,
            "execution_correct": pg_ex_correct if pg_adapter is not None else None,
            "execution_accuracy_pct": round(100.0 * pg_ex_correct / total, 2)
            if pg_adapter is not None
            else None,
        },
        "mysql": {
            "transpile_and_ast_valid": mysql_transpile_valid,
            "transpile_valid_pct": round(100.0 * mysql_transpile_valid / total, 2),
            "live_execution_tested": mysql_adapter is not None,
            "execution_correct": mysql_ex_correct if mysql_adapter is not None else None,
            "execution_accuracy_pct": round(100.0 * mysql_ex_correct / total, 2)
            if mysql_adapter is not None
            else None,
        },
        "details": details,
    }

    out_dir = Path("results")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_path = out_dir / f"{args.out_prefix}_{ts}.json"
    latest_path = out_dir / f"{args.out_prefix}_latest.json"
    ts_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    latest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {k: payload[k] for k in ("total", "sqlite", "postgres", "mysql", "elapsed_seconds")},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
