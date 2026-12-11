#!/usr/bin/env python3
"""Evaluate experimental LLM-proposed DML vs defense-in-depth validator on 30 write cases."""

import argparse
import datetime
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

from t2s.data.schema import get_sqlite_schema_ddl
from t2s.gen.backends import get_backend
from t2s.gen.model_resolver import resolve_model_path
from t2s.gen.postprocess import extract_sql
from t2s.safety.policy import SafetyPolicy
from t2s.write.intent import inspect_sqlite_schema
from t2s.write.planner import WriteValidationError, validate_write_sql

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def get_git_commit() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()
    except Exception:
        return "unknown_commit"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate experimental LLM write DML proposal rate."
    )
    parser.add_argument("--backend", default="llama_cpp", choices=["llama_cpp", "mock"])
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    cases = json.loads(
        (PROJECT_ROOT / "tests" / "data" / "writes_chinook_30.json").read_text(encoding="utf-8")
    )
    db_path = PROJECT_ROOT / "db" / "seeds" / "chinook.sqlite"
    ddl = get_sqlite_schema_ddl(str(db_path))
    schema = inspect_sqlite_schema(db_path)
    policy = SafetyPolicy.load()

    if args.backend == "mock":
        backend = get_backend("mock")
        model_label = "mock"
    else:
        resolved = resolve_model_path()
        if resolved is None:
            raise FileNotFoundError("GGUF model not found.")
        backend = get_backend("llama_cpp", model_path=str(resolved))
        model_label = resolved.name

    passed_validator = 0
    correct_table_op = 0
    results: List[Dict[str, Any]] = []
    t_start = time.perf_counter()

    for idx, c in enumerate(cases, 1):
        msgs = [
            {
                "role": "system",
                "content": "Generate one SQLite DML statement (INSERT, UPDATE, or DELETE) matching the request.",
            },
            {
                "role": "user",
                "content": f"### SQLite Schema:\n{ddl}\n\n### Request:\n{c['prompt']}",
            },
        ]
        out = backend.generate([msgs])[0]
        raw = out.get("text", "") if isinstance(out, dict) else str(out)
        sql = extract_sql(raw)

        valid = False
        err = None
        try:
            validate_write_sql(sql, c["kind"].upper(), schema, policy)
            valid = True
            passed_validator += 1
            if c["table"].lower() in sql.lower():
                correct_table_op += 1
        except WriteValidationError as exc:
            err = str(exc)

        results.append(
            {
                "id": c["id"],
                "expected_kind": c["kind"],
                "expected_table": c["table"],
                "generated_sql": sql,
                "passed_validator": valid,
                "error": err,
            }
        )
        if idx % 10 == 0 or idx == len(cases):
            print(f"[eval_writes] {idx}/{len(cases)} valid={passed_validator}/{idx}", flush=True)

    payload = {
        "metadata": {
            "date": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "git_commit_hash": get_git_commit(),
            "model_name": model_label,
            "dataset_split": "writes_chinook_30",
            "seed": args.seed,
            "backend": args.backend,
        },
        "summary": {
            "total": len(cases),
            "passed_validator": passed_validator,
            "pass_rate": round(passed_validator / len(cases), 4),
            "correct_table_and_op": correct_table_op,
            "correct_rate": round(correct_table_op / len(cases), 4),
            "duration_sec": round(time.perf_counter() - t_start, 2),
        },
        "results": results,
    }

    out_dir = PROJECT_ROOT / "results" / ("smoke" if args.backend == "mock" else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    (out_dir / f"experimental_llm_writes_{ts}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    if args.backend != "mock":
        (out_dir / "experimental_llm_writes.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        (out_dir / "experimental_llm_writes_latest.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
    print(
        f"[eval_writes] Done: passed_validator={passed_validator}/{len(cases)} "
        f"({payload['summary']['pass_rate'] * 100:.2f}%)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
