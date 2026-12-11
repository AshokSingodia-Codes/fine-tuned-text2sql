"""Text-to-SQL Assistant CLI entrypoint (`t2s`)."""

import argparse
import json
import os
import sqlite3
import sys
import traceback
from pathlib import Path
from typing import List, Optional, Tuple

from t2s.db.resolve import (
    SUPPORTED_SQLITE_EXTENSIONS,
    DatabaseError,
    ResolvedDb,
    discover_sqlite_databases,
    resolve_database,
)
from t2s.gen.model_resolver import (
    DEFAULT_GGUF_FILENAME,
    DEFAULT_HF_REPO_ID,
    BackendLoadError,
    download_model,
    get_model_download_hint,
    get_repo_root,
    resolve_model_path,
)
from t2s.safety.policy import SafetyPolicy
from t2s.safety.validator import SQLValidator
from t2s.serving.service import Text2SQLService

MOCK_BANNER = "MOCK MODE: SQL is fake, not from the model"


def _prompt_download_if_interactive(filename: str = DEFAULT_GGUF_FILENAME) -> Optional[Path]:
    """Prompt the user to download the GGUF weights when running interactively."""
    if not sys.stdin.isatty():
        return None
    try:
        answer = input(
            f"\n  Model file '{filename}' not found (~1.9 GB).\n"
            f"  Download model from Hugging Face Hub ({DEFAULT_HF_REPO_ID})? [Y/n] "
        ).strip()
    except (KeyboardInterrupt, EOFError):
        print()
        return None
    if answer.lower() in ("", "y", "yes"):
        return download_model(repo_id=DEFAULT_HF_REPO_ID, filename=filename)
    return None


def _resolve_backend_and_model(
    backend_arg: str,
    use_mock: bool,
    model_arg: Optional[str],
    json_out: bool = False,
) -> Tuple[str, Optional[str]]:
    """Choose the backend cleanly without ever falling through silently to mock."""
    env_backend = os.getenv("MODEL_BACKEND", "").strip().lower()
    if use_mock or backend_arg == "mock" or (backend_arg == "auto" and env_backend == "mock"):
        return "mock", None

    if backend_arg in ("openai_compat", "transformers"):
        return backend_arg, model_arg

    # Explicit llama_cpp or auto
    resolved_model = resolve_model_path(cli_model=model_arg)
    if resolved_model is not None:
        return "llama_cpp", str(resolved_model)

    if not json_out:
        downloaded = _prompt_download_if_interactive()
        if downloaded is not None:
            return "llama_cpp", str(downloaded)

    raise BackendLoadError(
        "No GGUF model found locally.\n"
        f"Download the fine-tuned model (~1.9 GB) with:\n  {get_model_download_hint()}\n"
        "Or pass --model /path/to/model.gguf, or pass --mock explicitly for placeholder output."
    )


def _discover_default_databases() -> List[Path]:
    search_dirs: List[Path] = [Path.cwd()]
    repo_root = get_repo_root()
    if repo_root is not None:
        search_dirs = [
            repo_root / "db" / "seeds",
            repo_root / "db" / "uploads",
            repo_root,
        ]
    return discover_sqlite_databases(search_dirs)


def _resolve_target_db(args: argparse.Namespace) -> Tuple[ResolvedDb, Optional[str]]:
    """Resolve CLI --db / --db-dir / interactive picker into a ResolvedDb."""
    if args.db_dir:
        db_dir = Path(args.db_dir).expanduser().resolve()
        if not db_dir.is_dir():
            raise DatabaseError(f"Database directory not found: '{db_dir}'.")
        if not args.db_id:
            flat = sorted(
                p.stem for ext in SUPPORTED_SQLITE_EXTENSIONS for p in db_dir.glob(f"*{ext}")
            )
            nested = sorted(
                p.parent.name
                for ext in SUPPORTED_SQLITE_EXTENSIONS
                for p in db_dir.glob(f"*/*{ext}")
            )
            all_dbs = sorted(set(flat + nested))
            if not all_dbs:
                raise DatabaseError(f"No SQLite database files found in: '{db_dir}'.")
            print(f"\n  Available databases in {db_dir} ({len(all_dbs)} total):")
            for d in all_dbs:
                print(f"    - {d}")
            print("\n  Re-run with --db-id <name> to select one.\n")
            raise SystemExit(0)
        resolved = resolve_database(args.db_id, db_base_dir=str(db_dir))
        return resolved, str(db_dir)

    if args.db:
        resolved = resolve_database(args.db)
        return resolved, str(resolved.path.parent)

    discovered = _discover_default_databases()
    if not discovered:
        raise DatabaseError(
            "No SQLite database found. Pass --db /path/to/database.sqlite or place a SQLite file in db/seeds/."
        )

    if len(discovered) == 1 or not sys.stdin.isatty():
        chosen = discovered[0]
        print(f"\n  [Database] Using auto-detected database: {chosen.name}")
    else:
        print(f"\n  Found {len(discovered)} SQLite databases:")
        for idx, p in enumerate(discovered, 1):
            print(f"    [{idx}] {p.name} ({p})")
        print()
        while True:
            try:
                choice = input(f"  Select database (1-{len(discovered)}) [default: 1]: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\n  Cancelled.")
                raise SystemExit(0)
            if not choice:
                chosen = discovered[0]
                break
            if choice.isdigit() and 1 <= int(choice) <= len(discovered):
                chosen = discovered[int(choice) - 1]
                break
            print(f"  Invalid choice '{choice}'. Enter a number from 1 to {len(discovered)}.")

    resolved = resolve_database(str(chosen))
    return resolved, str(resolved.path.parent)


def _build_service(
    resolved_db: ResolvedDb, db_dir: Optional[str], backend: str, model_path: Optional[str]
) -> Text2SQLService:
    svc = Text2SQLService(
        backend_name=backend,
        model_path=model_path,
        db_base_dir=db_dir or str(resolved_db.path.parent),
    )
    svc.db_registry.register_db_file(str(resolved_db.path), db_id=resolved_db.db_id)
    return svc


def _print_result(result: dict, is_mock: bool = False, json_out: bool = False) -> None:
    if json_out:
        payload = dict(result)
        if is_mock:
            payload["mock_warning"] = MOCK_BANNER
        print(json.dumps(payload, indent=2, default=str))
        return

    print()
    if is_mock:
        print(f"  [!] {MOCK_BANNER}")

    allowed = result.get("allowed", False)
    sql = result.get("sql", "")
    reasons = result.get("reasons", [])
    rows = result.get("rows", [])
    columns = result.get("columns", [])
    timings = result.get("timings_ms", {})

    if allowed:
        print("  [OK] ALLOWED", end="")
    else:
        print("  [!!] BLOCKED BY GUARDRAIL", end="")

    if result.get("consensus_score"):
        print(f"  [Consensus: {result['consensus_score']} agreed]", end="")
    if result.get("retried"):
        print("  [Self-corrected]", end="")
    print()

    print(f"\n  Generated SQL:\n  {'-' * 60}")
    for line in (sql or "-- No SQL generated").splitlines():
        print(f"  {line}")

    if not allowed and reasons:
        print("\n  Block reason(s):")
        for r in reasons:
            print(f"    - {r}")

    if allowed and columns:
        print(f"\n  Results ({result.get('row_count', len(rows))} rows):")
        col_w = [
            max(
                len(str(c)),
                max((len(str(r[i] if r[i] is not None else "NULL")) for r in rows), default=0),
            )
            for i, c in enumerate(columns)
        ]
        header = "  | " + " | ".join(str(c).ljust(col_w[i]) for i, c in enumerate(columns)) + " |"
        sep = "  +" + "+".join("-" * (w + 2) for w in col_w) + "+"
        print(sep)
        print(header)
        print(sep)
        for row in rows[:50]:
            print(
                "  | "
                + " | ".join(
                    str(v if v is not None else "NULL").ljust(col_w[i]) for i, v in enumerate(row)
                )
                + " |"
            )
        print(sep)
        if result.get("row_count", 0) > 50:
            print(f"  ... (showing 50 of {result['row_count']} rows)")

    t_total = timings.get("total_ms", 0)
    t_inf = timings.get("inference_ms", 0)
    print(f"\n  Timing: total={t_total}ms  inference={t_inf}ms\n")


def _validate_mode(sql: str) -> None:
    policy = SafetyPolicy.load()
    validator = SQLValidator(policy)
    verdict = validator.validate(sql)
    print()
    if verdict.allowed:
        print("  [OK] ALLOWED by AST guardrail")
        if verdict.rewritten_sql and verdict.rewritten_sql != sql:
            print(f"  Rewritten: {verdict.rewritten_sql}")
    else:
        print("  [!!] BLOCKED by AST guardrail")
        for r in verdict.reasons:
            print(f"    - {r}")
    print()


def _list_tables(resolved_db: ResolvedDb) -> None:
    size_kb = resolved_db.path.stat().st_size // 1024
    print(f"\n  Tables in [{resolved_db.db_id}]  ({size_kb} KB)")
    print(f"  {'-' * 48}")
    conn = sqlite3.connect(f"file:{resolved_db.path.as_posix()}?mode=ro", uri=True)
    try:
        c = conn.cursor()
        for tbl in resolved_db.tables:
            try:
                c.execute(f'SELECT COUNT(*) FROM "{tbl}"')
                cnt = c.fetchone()[0]
            except Exception:
                cnt = "?"
            print(f"  {tbl:<40} {str(cnt):>8} rows")
    finally:
        conn.close()
    print()


def _interactive_mode(svc: Text2SQLService, db_id: str, consensus: bool, n_samples: int) -> None:
    print("\n  ============================================================")
    print(f"  Text-to-SQL Interactive Session  [Database: {db_id}]")
    if svc.is_mock:
        print(f"  [!] {MOCK_BANNER}")
    print("  ============================================================")
    print("  • Type your question in plain English")
    print("  • Type 'exit', 'quit', or Ctrl-C to leave\n")
    while True:
        try:
            question = input(f"  [{db_id}] > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n  Goodbye.")
            break
        if not question:
            continue
        if question.lower() in ("exit", "quit", "q"):
            print("  Goodbye.")
            break
        result = svc.process_query(
            db_id=db_id,
            question=question,
            include_sample_rows=False,
            enable_consensus=consensus,
            n_samples=n_samples,
        )
        _print_result(result, is_mock=svc.is_mock)


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="t2s",
        description="Text-to-SQL Assistant CLI — Query any SQLite database in plain English.",
    )
    db_group = parser.add_mutually_exclusive_group()
    db_group.add_argument("--db", metavar="FILE", help="Path to a SQLite database file")
    db_group.add_argument(
        "--db-dir", metavar="DIR", help="Directory containing SQLite files (use with --db-id)"
    )
    parser.add_argument("--db-id", metavar="NAME", help="Database ID when using --db-dir")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--question", "-q", metavar="TEXT", help="Natural language question")
    mode.add_argument("--interactive", "-i", action="store_true", help="Start interactive REPL")
    mode.add_argument(
        "--validate", metavar="SQL", help="Validate raw SQL through the safety guardrail"
    )

    parser.add_argument(
        "--backend",
        default="auto",
        choices=["auto", "llama_cpp", "openai_compat", "transformers", "mock"],
        help="Inference backend (default: auto — uses real GGUF model, never silent mock)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Explicitly run with MockBackend (emits placeholder SQL with clear banner)",
    )
    parser.add_argument("--model", default=None, metavar="PATH", help="Path to GGUF model weights")
    parser.add_argument("--consensus", action="store_true", help="Enable majority voting consensus")
    parser.add_argument("--n-samples", type=int, default=5, help="Candidate count for voting")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--list-tables", action="store_true", help="List tables and row counts")
    parser.add_argument(
        "--debug", action="store_true", help="Print full tracebacks on unexpected errors"
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Run the `t2s` CLI entrypoint cleanly with friendly error messages."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.validate:
            _validate_mode(args.validate)
            return 0

        resolved_db, db_dir = _resolve_target_db(args)

        if args.list_tables:
            _list_tables(resolved_db)
            return 0

        backend_to_use, model_path = _resolve_backend_and_model(
            backend_arg=args.backend,
            use_mock=bool(args.mock),
            model_arg=args.model,
            json_out=bool(args.json),
        )
        svc = _build_service(resolved_db, db_dir, backend_to_use, model_path)

        interactive = bool(args.interactive) or (not args.question and not args.list_tables)
        if args.question:
            result = svc.process_query(
                db_id=resolved_db.db_id,
                question=args.question,
                include_sample_rows=False,
                enable_consensus=bool(args.consensus),
                n_samples=args.n_samples,
            )
            _print_result(result, is_mock=svc.is_mock, json_out=bool(args.json))
            return 0

        if interactive:
            _interactive_mode(svc, resolved_db.db_id, bool(args.consensus), args.n_samples)
            return 0

        print(f"\n  Connected to database: {resolved_db.db_id}")
        print("  Use --question 'your question' or --interactive\n")
        return 0

    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 0
    except (DatabaseError, BackendLoadError, FileNotFoundError, ValueError) as exc:
        if args.debug:
            traceback.print_exc()
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if args.debug:
            traceback.print_exc()
        else:
            print(
                f"[ERROR] {exc}\nHint: Re-run with --debug for the full traceback.",
                file=sys.stderr,
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
