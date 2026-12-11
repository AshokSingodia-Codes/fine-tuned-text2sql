#!/usr/bin/env python3
"""Phase 0 baseline: run 15 Chinook questions through the existing CLI with the real GGUF model."""

import argparse
import datetime
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent

CHINOOK_QUESTIONS: List[str] = [
    "How many artists are there?",
    "List all genres in the database.",
    "Find the names of all albums by the artist AC/DC.",
    "What are the top 5 longest tracks by duration in milliseconds?",
    "How many customers live in Brazil?",
    "What is the total invoice amount for each billing country?",
    "List the first and last names of all employees who are Sales Support Agents.",
    "Which artist has the most albums?",
    "What is the average unit price of tracks in the Rock genre?",
    "Find the names of customers who have spent more than 40 in total.",
    "How many playlists exist in the database?",
    "Which album has the highest number of tracks?",
    "List all tracks composed by Johann Sebastian Bach.",
    "What is the total revenue generated in the year 2009?",
    "How many tracks are in the playlist named Grunge?",
]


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


def analyze_output_shape(sql_text: str) -> Dict[str, Any]:
    """Detect markdown fences, prose, or multiple statements in CLI output."""
    text = sql_text or ""
    has_fence = "```" in text
    stripped = text.strip()
    starts_with_sql = bool(re.match(r"^(SELECT|WITH)\b", stripped, re.IGNORECASE))
    has_prose = not starts_with_sql and bool(stripped)
    semi_count = stripped.rstrip(";").count(";")
    has_multiple_statements = semi_count > 0
    return {
        "has_fence": has_fence,
        "has_prose": has_prose,
        "has_multiple_statements": has_multiple_statements,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run 15 Chinook questions through scripts/query_cli.py with real llama_cpp model."
    )
    parser.add_argument("--seed", type=int, default=42, help="Reproducibility seed (Rule R2)")
    parser.add_argument(
        "--db",
        type=str,
        default="db/seeds/chinook.sqlite",
        help="Path to Chinook SQLite database",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf",
        help="Path to GGUF model weights",
    )
    args = parser.parse_args()

    results_dir = PROJECT_ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    items: List[Dict[str, Any]] = []
    fenced_count = 0
    prose_count = 0
    multi_stmt_count = 0
    allowed_count = 0
    non_empty_rows_count = 0

    for idx, q in enumerate(CHINOOK_QUESTIONS, 1):
        cmd = [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "query_cli.py"),
            "--db",
            args.db,
            "--backend",
            "llama_cpp",
            "--model",
            args.model,
            "--question",
            q,
            "--json",
        ]
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, cwd=PROJECT_ROOT, capture_output=True, text=True)
        wall_sec = round(time.perf_counter() - t0, 3)

        parsed: Dict[str, Any] = {}
        error_msg = None
        if proc.returncode != 0:
            error_msg = proc.stderr.strip() or f"CLI exited with code {proc.returncode}"
        else:
            try:
                parsed = json.loads(proc.stdout)
            except Exception as exc:
                error_msg = f"Invalid JSON from CLI: {exc} | stdout={proc.stdout[:200]}"

        sql_out = parsed.get("sql", "")
        attempts = parsed.get("attempts", [])
        initial_sql = attempts[0].get("sql", sql_out) if attempts else sql_out
        shape = analyze_output_shape(initial_sql)
        if shape["has_fence"]:
            fenced_count += 1
        if shape["has_prose"]:
            prose_count += 1
        if shape["has_multiple_statements"]:
            multi_stmt_count += 1
        if parsed.get("allowed"):
            allowed_count += 1
        if parsed.get("row_count", 0) > 0:
            non_empty_rows_count += 1

        record = {
            "index": idx,
            "question": q,
            "returncode": proc.returncode,
            "wall_sec": wall_sec,
            "sql": sql_out,
            "initial_attempt_sql": initial_sql,
            "allowed": parsed.get("allowed", False),
            "reasons": parsed.get("reasons", []),
            "columns": parsed.get("columns", []),
            "rows": parsed.get("rows", []),
            "row_count": parsed.get("row_count", 0),
            "attempts": attempts,
            "timings_ms": parsed.get("timings_ms", {}),
            "output_shape": shape,
            "error": error_msg,
        }
        items.append(record)
        print(
            f"[{idx:02d}/15] allowed={record['allowed']} rows={record['row_count']} "
            f"wall={wall_sec}s sql={sql_out!r}"
        )

    payload: Dict[str, Any] = {
        "metadata": {
            "date": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "git_commit_hash": get_git_commit(),
            "model_name": args.model,
            "dataset_split": "chinook_baseline_15",
            "seed": args.seed,
            "backend": "llama_cpp",
            "db_path": args.db,
        },
        "summary": {
            "total_questions": len(items),
            "allowed_count": allowed_count,
            "non_empty_rows_count": non_empty_rows_count,
            "fenced_output_count": fenced_count,
            "prose_output_count": prose_count,
            "multiple_statements_count": multi_stmt_count,
        },
        "results": items,
    }

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    ts_path = results_dir / f"baseline_real_model_cli_{ts}.json"
    latest_path = results_dir / "baseline_real_model_cli_latest.json"
    exact_path = results_dir / "baseline_real_model_cli.json"

    for p in (ts_path, latest_path, exact_path):
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"Saved baseline results to {exact_path}, {latest_path}, {ts_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
