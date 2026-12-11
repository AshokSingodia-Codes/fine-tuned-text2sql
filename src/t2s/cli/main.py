"""Text-to-SQL Assistant CLI entrypoint (`t2s`)."""

import argparse
import getpass
import io
import json
import os
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from t2s.chat.followup import FollowUpResolver
from t2s.chat.session import ConversationSession
from t2s.cli.config_store import (
    add_or_update_connection,
    get_config_path,
    load_config,
    set_active_connection,
)
from t2s.cli.display import (
    format_friendly_block_reasons,
    render_schema_details,
    render_schema_model,
    render_table,
)
from t2s.cli.doctor import run_doctor
from t2s.cli.suggestions import suggest_questions_for_schema, suggest_questions_for_sqlite
from t2s.db.adapters.base import DatabaseAdapter
from t2s.db.adapters.sqlalchemy_adapter import MySQLAdapter, PostgresAdapter
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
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
from t2s.write.backup import list_backups, restore_latest_snapshot
from t2s.write.coordinator import WriteCoordinator

MOCK_BANNER = "MOCK MODE: SQL is fake, not from the model"
SUBCOMMANDS = {"ask", "connect", "connections", "use", "schema", "doctor", "ui", "serve"}


@dataclass
class TargetConnection:
    """Unified connection handle wrapping SQLite, PostgreSQL, or MySQL adapters."""

    adapter: DatabaseAdapter
    db_id: str
    tables: List[str]
    resolved_db: Optional[ResolvedDb] = None
    db_dir: Optional[str] = None
    saved_allow_writes: bool = False


def _is_remote_url(target: str) -> bool:
    low = (target or "").strip().lower()
    return low.startswith(("postgresql://", "postgres://", "postgresql+", "mysql://", "mysql+"))


def _resolve_url_adapter(
    url: str,
    password_env: str = "",
    db_id: Optional[str] = None,
) -> DatabaseAdapter:
    parsed = urlparse(url.strip())
    pw: Optional[str] = None
    if password_env:
        pw = os.getenv(password_env)
    if pw is None and parsed.password is None and parsed.username and sys.stdin.isatty():
        pw = getpass.getpass(f"  Database password for {parsed.username}@{parsed.hostname}: ")
    scheme = parsed.scheme.lower()
    if scheme.startswith("mysql"):
        return MySQLAdapter(url=url, password=pw, db_id=db_id)
    return PostgresAdapter(url=url, password=pw, db_id=db_id)


def _resolve_target_connection(
    db_arg: Optional[str],
    db_dir_arg: Optional[str] = None,
    db_id_arg: Optional[str] = None,
    interactive_onboarding: bool = False,
) -> TargetConnection:
    """Resolve either SQLite paths or saved/direct Postgres/MySQL URLs into an adapter."""
    if not db_dir_arg:
        active_name, conns = load_config()
        if db_arg and _is_remote_url(db_arg):
            adapter = _resolve_url_adapter(db_arg)
            schema = adapter.introspect_schema()
            return TargetConnection(
                adapter=adapter,
                db_id=adapter.db_id,
                tables=[t.name for t in schema.tables],
            )
        if (
            db_arg
            and db_arg in conns
            and conns[db_arg].dialect in ("postgres", "postgresql", "mysql")
        ):
            saved = conns[db_arg]
            adapter = _resolve_url_adapter(
                saved.target, password_env=saved.password_env, db_id=saved.name
            )
            schema = adapter.introspect_schema()
            return TargetConnection(
                adapter=adapter,
                db_id=adapter.db_id,
                tables=[t.name for t in schema.tables],
                saved_allow_writes=saved.allow_writes,
            )
        if not db_arg and active_name and active_name in conns:
            saved = conns[active_name]
            if saved.dialect in ("postgres", "postgresql", "mysql"):
                adapter = _resolve_url_adapter(
                    saved.target, password_env=saved.password_env, db_id=saved.name
                )
                schema = adapter.introspect_schema()
                return TargetConnection(
                    adapter=adapter,
                    db_id=adapter.db_id,
                    tables=[t.name for t in schema.tables],
                    saved_allow_writes=saved.allow_writes,
                )

    resolved_db, db_dir = _resolve_db_from_target(
        db_arg,
        db_dir_arg,
        db_id_arg,
        interactive_onboarding=interactive_onboarding,
    )
    _, conns = load_config()
    saved_rw = False
    if db_arg and db_arg in conns:
        saved_rw = conns[db_arg].allow_writes
    elif not db_arg:
        active_name, _ = load_config()
        if active_name and active_name in conns:
            saved_rw = conns[active_name].allow_writes

    return TargetConnection(
        adapter=SQLiteAdapter(resolved_db.path, db_id=resolved_db.db_id),
        db_id=resolved_db.db_id,
        tables=resolved_db.tables,
        resolved_db=resolved_db,
        db_dir=db_dir,
        saved_allow_writes=saved_rw,
    )


def _prompt_download_if_interactive(
    filename: str = DEFAULT_GGUF_FILENAME,
    input_fn: Callable[[str], str] = input,
) -> Optional[Path]:
    """Prompt the user to download GGUF weights when running interactively."""
    if not sys.stdin.isatty():
        return None
    try:
        answer = input_fn(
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


def _resolve_db_from_target(
    db_arg: Optional[str],
    db_dir_arg: Optional[str] = None,
    db_id_arg: Optional[str] = None,
    input_fn: Callable[[str], str] = input,
    interactive_onboarding: bool = False,
) -> Tuple[ResolvedDb, Optional[str]]:
    """Resolve database from CLI flags, active saved connection, or onboarding picker."""
    if db_dir_arg:
        db_dir = Path(db_dir_arg).expanduser().resolve()
        if not db_dir.is_dir():
            raise DatabaseError(f"Database directory not found: '{db_dir}'.")
        if not db_id_arg:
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
        resolved = resolve_database(db_id_arg, db_base_dir=str(db_dir))
        return resolved, str(db_dir)

    if db_arg:
        # Check if db_arg matches a saved connection name first
        _, conns = load_config()
        if db_arg in conns and conns[db_arg].dialect == "sqlite":
            resolved = resolve_database(conns[db_arg].target)
            return resolved, str(resolved.path.parent)
        resolved = resolve_database(db_arg)
        return resolved, str(resolved.path.parent)

    # Check active saved connection
    active_name, conns = load_config()
    if active_name and active_name in conns and conns[active_name].dialect == "sqlite":
        saved = conns[active_name]
        if Path(saved.target).expanduser().is_file():
            resolved = resolve_database(saved.target)
            return resolved, str(resolved.path.parent)

    discovered = _discover_default_databases()
    if not interactive_onboarding or (not sys.stdin.isatty() and input_fn is input):
        if not discovered:
            raise DatabaseError(
                "No SQLite database found. Pass --db /path/to/database.sqlite or run `t2s connect <path>`."
            )
        chosen = discovered[0]
        print(f"\n  [Database] Using auto-detected database: {chosen.name}")
        resolved = resolve_database(str(chosen))
        return resolved, str(resolved.path.parent)

    # First-run interactive guidance: pick detected DB or paste a custom path
    print("\n  Welcome to Text-to-SQL Assistant! Let's pick a database:")
    if discovered:
        for idx, p in enumerate(discovered, 1):
            print(f"    [{idx}] {p.name} ({p})")
        print("    [P] Paste a custom SQLite file path (.sqlite, .sqlite3, .db)")
    else:
        print("    No sample databases auto-detected. Paste a SQLite file path below.")

    while True:
        try:
            prompt_str = (
                f"  Select (1-{len(discovered)}, P to paste path) [default: 1]: "
                if discovered
                else "  Database file path: "
            )
            choice = input_fn(prompt_str).strip()
        except (KeyboardInterrupt, EOFError):
            print("\n  Cancelled.")
            raise SystemExit(0)

        if not choice and discovered:
            chosen_target = str(discovered[0])
            break
        if choice.lower() == "p" or not discovered:
            if choice.lower() == "p":
                choice = input_fn("  Enter SQLite file path: ").strip().strip('"').strip("'")
            if not choice:
                continue
            chosen_target = choice
            break
        if choice.isdigit() and 1 <= int(choice) <= len(discovered):
            chosen_target = str(discovered[int(choice) - 1])
            break
        # Also allow pasting a path directly
        if any(sep in choice for sep in ("/", "\\", ".")) or Path(choice).expanduser().exists():
            chosen_target = choice.strip('"').strip("'")
            break
        print(f"  Invalid selection '{choice}'.")

    resolved = resolve_database(chosen_target)
    return resolved, str(resolved.path.parent)


def _build_service(
    resolved_db: Optional[ResolvedDb],
    db_dir: Optional[str],
    backend: str,
    model_path: Optional[str],
) -> Text2SQLService:
    fallback_dir = db_dir or (
        str(resolved_db.path.parent) if resolved_db else "data/raw/spider/database"
    )
    svc = Text2SQLService(
        backend_name=backend,
        model_path=model_path,
        db_base_dir=fallback_dir,
    )
    if resolved_db is not None:
        svc.db_registry.register_db_file(str(resolved_db.path), db_id=resolved_db.db_id)
    return svc


def _print_result(
    result: Dict[str, Any],
    is_mock: bool = False,
    json_out: bool = False,
    show_sql: bool = True,
    interactive_pager: bool = False,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> None:
    if json_out:
        payload = dict(result)
        if is_mock:
            payload["mock_warning"] = MOCK_BANNER
        print_fn(json.dumps(payload, indent=2, default=str))
        return

    print_fn("")
    if is_mock:
        print_fn(f"  [!] {MOCK_BANNER}")

    allowed = result.get("allowed", False)
    sql = result.get("sql", "")
    reasons = result.get("reasons", [])
    rows = result.get("rows", [])
    columns = result.get("columns", [])
    timings = result.get("timings_ms", {})

    if allowed:
        status_line = "  [OK] ALLOWED"
    else:
        status_line = "  [!!] BLOCKED BY GUARDRAIL"

    if result.get("consensus_score"):
        status_line += f"  [Consensus: {result['consensus_score']} agreed]"
    if result.get("retried"):
        status_line += "  [Self-corrected]"
    print_fn(status_line)

    pruned = result.get("pruned_tables") or []
    if pruned:
        preview = ", ".join(pruned[:5]) + ("..." if len(pruned) > 5 else "")
        print_fn(f"  [Schema pruned: skipped {len(pruned)} unrelated table(s): {preview}]")

    if show_sql:
        print_fn(f"\n  Generated SQL:\n  {'-' * 60}")
        for line in (sql or "-- No SQL generated").splitlines():
            print_fn(f"  {line}")

    if not allowed and reasons:
        friendly = format_friendly_block_reasons(reasons)
        print_fn("\n  Why this was blocked:")
        for msg in friendly:
            print_fn(f"    - {msg}")

    if allowed and columns:
        render_table(
            columns=columns,
            rows=rows,
            row_count=result.get("row_count", len(rows)),
            truncated=bool(result.get("truncated", False)),
            interactive_pager=interactive_pager,
            input_fn=input_fn,
            print_fn=print_fn,
        )

    t_total = timings.get("total_ms", 0)
    t_inf = timings.get("inference_ms", 0)
    print_fn(f"\n  Timing: total={t_total}ms  inference={t_inf}ms\n")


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
        for msg in format_friendly_block_reasons(verdict.reasons):
            print(f"    - {msg}")
    print()


def _print_repl_help(print_fn: Callable[[str], None] = print) -> None:
    print_fn(
        "\n  Slash Commands:\n"
        "    /help            Show this help message\n"
        "    /schema          Inspect tables, columns, row counts, and foreign keys\n"
        "    /sql             Show the last generated SQL query\n"
        "    /sql off | on    Hide or show generated SQL automatically after each question\n"
        "    /history         List questions asked in this session\n"
        "    /clear           Reset conversation history\n"
        "    /undo            Revert the last write snapshot (available in write mode)\n"
        "    /exit            Leave the assistant\n"
        "\n  Tips: Ask questions in plain English (e.g. 'How many customers live in Brazil?').\n"
        "        To change data in Phase 4, restart with --allow-writes.\n"
    )


def run_interactive_repl(
    svc: Text2SQLService,
    resolved_db: Optional[ResolvedDb] = None,
    consensus: bool = False,
    n_samples: int = 5,
    followup_strategy: str = "prior_sql",
    allow_writes: bool = False,
    experimental_llm_writes: bool = False,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    adapter: Optional[DatabaseAdapter] = None,
) -> None:
    """Run interactive REPL with schema greeting, example questions, and slash commands."""
    if adapter is None:
        if resolved_db is None:
            raise ValueError("run_interactive_repl requires either resolved_db or adapter.")
        adapter = SQLiteAdapter(resolved_db.path, db_id=resolved_db.db_id)

    db_id = adapter.db_id
    if resolved_db is not None and adapter.dialect == "sqlite":
        table_names = list(resolved_db.tables)
        suggestions = suggest_questions_for_sqlite(resolved_db.path, limit=3)
        db_path_for_backup: Optional[Path] = resolved_db.path
    else:
        schema_model = adapter.introspect_schema()
        table_names = [t.name for t in schema_model.tables]
        suggestions = suggest_questions_for_schema(schema_model, limit=3)
        db_path_for_backup = getattr(adapter, "db_path", None)

    tables_preview = ", ".join(table_names[:8])
    if len(table_names) > 8:
        tables_preview += f", ... (+{len(table_names) - 8} more)"

    print_fn("\n  ============================================================")
    print_fn(f"  Text-to-SQL Interactive Assistant  [Database: {db_id} ({adapter.dialect})]")
    if svc.is_mock:
        print_fn(f"  [!] {MOCK_BANNER}")
    print_fn("  ============================================================")
    print_fn(f"  Tables ({len(table_names)}): {tables_preview}")

    if suggestions:
        print_fn("\n  Try asking:")
        for idx, q in enumerate(suggestions, 1):
            print_fn(f"    {idx}. {q}")

    print_fn("\n  Type a question in plain English, or /help for commands.\n")

    show_sql = True
    history: List[Dict[str, str]] = []
    last_sql = ""
    session = ConversationSession(db_id=db_id, max_turns=5)
    resolver = FollowUpResolver(
        strategy=followup_strategy,
        backend=svc.backend if followup_strategy == "llm_rewrite" else None,
    )
    write_coordinator = WriteCoordinator(
        db_path=db_path_for_backup,
        db_id=db_id,
        service=svc,
        allow_writes=allow_writes,
        experimental_llm_writes=experimental_llm_writes,
        adapter=adapter,
    )
    last_written_context: Optional[Dict[str, Any]] = None

    while True:
        try:
            raw_line = input_fn(f"  [{db_id}] > ").strip()
        except (KeyboardInterrupt, EOFError):
            print_fn("\n  Goodbye.")
            break

        if not raw_line:
            continue

        lower = raw_line.lower()
        if lower in ("exit", "quit", "q", "/exit", "/quit"):
            print_fn("  Goodbye.")
            break

        if raw_line.startswith("/"):
            parts = raw_line.split()
            cmd = parts[0].lower()
            arg = parts[1].lower() if len(parts) > 1 else ""

            if cmd == "/help":
                _print_repl_help(print_fn)
            elif cmd == "/schema":
                if resolved_db is not None and adapter.dialect == "sqlite":
                    render_schema_details(resolved_db.path, db_id, print_fn=print_fn)
                else:
                    render_schema_model(adapter.introspect_schema(), db_id, print_fn=print_fn)
            elif cmd == "/sql":
                if arg == "off":
                    show_sql = False
                    print_fn(
                        "  Auto-display of SQL turned OFF. Type /sql anytime to view last SQL."
                    )
                elif arg == "on":
                    show_sql = True
                    print_fn("  Auto-display of SQL turned ON.")
                elif last_sql:
                    print_fn(f"\n  Last SQL:\n    {last_sql}\n")
                else:
                    print_fn("  No SQL has been generated yet in this session.")
            elif cmd == "/history":
                if not history:
                    print_fn("  No questions asked yet in this session.")
                else:
                    print_fn("")
                    for i, item in enumerate(history, 1):
                        print_fn(f"  [{i}] {item['question']}")
                        print_fn(f"      SQL: {item['sql']}")
                    print_fn("")
            elif cmd == "/clear":
                history.clear()
                session.reset()
                last_sql = ""
                print_fn("  Conversation history cleared.")
            elif cmd == "/undo":
                if adapter.dialect != "sqlite" or db_path_for_backup is None:
                    print_fn(
                        f"  Backup snapshots for /undo are only available on SQLite; {adapter.dialect} writes rely on transaction rollback during [y/N] confirmation."
                    )
                else:
                    snaps = list_backups(db_path_for_backup)
                    if not snaps:
                        print_fn("  No backup snapshots available to restore for this database.")
                    else:
                        latest = snaps[0]
                        try:
                            ans = (
                                input_fn(f"  Restore backup '{latest.name}'? [y/N] ")
                                .strip()
                                .lower()
                            )
                        except (EOFError, KeyboardInterrupt):
                            ans = "n"
                        if ans in ("y", "yes"):
                            restored = restore_latest_snapshot(db_path_for_backup)
                            if restored:
                                print_fn(f"  [OK] Restored database from '{restored.name}'.")
                            else:
                                print_fn("  No snapshot restored.")
                        else:
                            print_fn("  Undo cancelled.")
            else:
                print_fn(f"  Unknown command '{cmd}'. Type /help for available commands.")
            continue

        # Check write intent first (writes are isolated from the SELECT-only read path)
        write_res = write_coordinator.handle_text_request(
            raw_line,
            last_written_context=last_written_context,
            input_fn=input_fn,
            print_fn=print_fn,
        )
        if write_res is not None:
            if write_res.get("applied"):
                last_written_context = write_res
                if write_res.get("sql"):
                    last_sql = write_res["sql"]
                    history.append({"question": raw_line, "sql": last_sql})
            continue

        res_ctx = resolver.resolve(raw_line, session)
        if res_ctx.clarifying_question:
            print_fn(f"  Clarification needed: {res_ctx.clarifying_question}")
            continue

        query_to_run = res_ctx.standalone_question
        shown_q = res_ctx.display_question or query_to_run
        if res_ctx.is_followup and shown_q != raw_line:
            print_fn(f"  Interpreting as: {shown_q}")

        result = svc.process_query_with_adapter(
            adapter=adapter,
            question=query_to_run,
            include_sample_rows=False,
            enable_consensus=consensus,
            n_samples=n_samples,
        )
        last_sql = result.get("sql", "")
        history.append({"question": raw_line, "sql": last_sql})
        if result.get("allowed"):
            session.record_turn(
                question=raw_line,
                standalone_question=shown_q,
                sql=last_sql,
                columns=result.get("columns", []),
                rows=result.get("rows", []),
                row_count=result.get("row_count", 0),
            )
        _print_result(
            result,
            is_mock=svc.is_mock,
            show_sql=show_sql,
            interactive_pager=True,
            input_fn=input_fn,
            print_fn=print_fn,
        )


def _handle_connect(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s connect",
        description="Save a SQLite file path or database URL in ~/.t2s/config.toml (never stores passwords).",
    )
    parser.add_argument("target", help="Path to SQLite file or database URL")
    parser.add_argument("--name", default=None, help="Alias name for this connection")
    parser.add_argument(
        "--password-env",
        default="",
        help="Environment variable holding database password (for Postgres/MySQL)",
    )
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="Allow confirmed write operations on this connection",
    )
    args = parser.parse_args(argv)

    if "://" not in args.target:
        resolved = resolve_database(args.target)
        target_to_save = str(resolved.path)
    else:
        target_to_save = args.target

    saved, stripped_pw = add_or_update_connection(
        target=target_to_save,
        name=args.name,
        password_env=args.password_env,
        allow_writes=bool(args.allow_writes),
        make_active=True,
    )
    print(f"  [OK] Saved and activated connection '{saved.name}' ({saved.dialect}): {saved.target}")
    print(f"  Config file: {get_config_path()}")
    if stripped_pw:
        print(
            "  [SECURITY] Plaintext password was removed from URL before saving. "
            "Pass --password-env ENV_NAME or enter it when prompted."
        )
    return 0


def _handle_connections(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s connections", description="List all saved database connections."
    )
    parser.parse_args(argv)
    active, conns = load_config()
    if not conns:
        print("  No saved connections yet. Add one with: t2s connect /path/to/db.sqlite")
        return 0
    print(f"\n  Saved Connections ({get_config_path()}):")
    print(f"  {'-' * 60}")
    for name in sorted(conns):
        c = conns[name]
        marker = "*" if name == active else " "
        rw = "read-write" if c.allow_writes else "read-only"
        print(f"  {marker} {name:<18} [{c.dialect}, {rw}] {c.target}")
    print()
    return 0


def _handle_use(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s use", description="Switch the active saved database connection."
    )
    parser.add_argument("name", help="Saved connection name")
    args = parser.parse_args(argv)
    conn = set_active_connection(args.name)
    print(f"  [OK] Active connection set to '{conn.name}' ({conn.target})")
    return 0


def _handle_schema(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s schema", description="Show tables, columns, row counts, and foreign keys."
    )
    parser.add_argument(
        "--db", default=None, help="Database file path, URL, or saved connection name"
    )
    parser.add_argument("--db-dir", default=None, help="Database directory")
    parser.add_argument("--db-id", default=None, help="Database ID in --db-dir")
    args = parser.parse_args(argv)
    target = _resolve_target_connection(args.db, args.db_dir, args.db_id)
    if target.resolved_db is not None and target.adapter.dialect == "sqlite":
        render_schema_details(target.resolved_db.path, target.db_id)
    else:
        render_schema_model(target.adapter.introspect_schema(), target.db_id)
    return 0


def _handle_doctor(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s doctor",
        description="Verify Python, llama-cpp-python, GGUF model file, and database access.",
    )
    parser.add_argument("--db", default=None, help="Optional SQLite database path to test")
    parser.add_argument("--model", default=None, help="Optional GGUF model path to test")
    args = parser.parse_args(argv)
    return run_doctor(db_target=args.db, model_path=args.model)


def _handle_ask(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="t2s ask", description="Ask one natural language question against a database."
    )
    parser.add_argument("question", help="Natural language question in plain English")
    parser.add_argument(
        "--db", default=None, help="SQLite file path, URL, or saved connection name"
    )
    parser.add_argument("--db-dir", default=None, help="Directory containing SQLite files")
    parser.add_argument("--db-id", default=None, help="Database ID when using --db-dir")
    parser.add_argument(
        "--backend",
        default="auto",
        choices=["auto", "llama_cpp", "openai_compat", "transformers", "mock"],
    )
    parser.add_argument("--mock", action="store_true", help="Explicitly use fake MockBackend")
    parser.add_argument("--model", default=None, help="Path to GGUF model file")
    parser.add_argument("--consensus", action="store_true", help="Enable majority voting")
    parser.add_argument("--n-samples", type=int, default=5, help="Consensus candidates")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="Enable confirmed transactional INSERT/UPDATE/DELETE operations",
    )
    args = parser.parse_args(argv)

    target = _resolve_target_connection(args.db, args.db_dir, args.db_id)
    backend_to_use, model_path = _resolve_backend_and_model(
        backend_arg=args.backend,
        use_mock=bool(args.mock),
        model_arg=args.model,
        json_out=bool(args.json),
    )
    svc = _build_service(target.resolved_db, target.db_dir, backend_to_use, model_path)
    wc = WriteCoordinator(
        db_path=target.resolved_db.path if target.resolved_db else None,
        db_id=target.db_id,
        service=svc,
        allow_writes=bool(args.allow_writes) or target.saved_allow_writes,
        adapter=target.adapter,
    )
    write_res = wc.handle_text_request(args.question)
    if write_res is not None:
        return 0 if write_res.get("applied") or write_res.get("status") != "disabled" else 1
    result = svc.process_query_with_adapter(
        adapter=target.adapter,
        question=args.question,
        include_sample_rows=False,
        enable_consensus=bool(args.consensus),
        n_samples=args.n_samples,
    )
    _print_result(result, is_mock=svc.is_mock, json_out=bool(args.json))
    return 0


def _handle_ui(argv: List[str]) -> int:
    import subprocess
    import webbrowser

    parser = argparse.ArgumentParser(
        prog="t2s ui",
        description="Launch the local Web UI (FastAPI + React) and API server.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument("--db-dir", default=None, help="Directory of SQLite databases to serve")
    parser.add_argument("--model", default=None, help="Path to GGUF model weights")
    parser.add_argument("--mock", action="store_true", help="Explicitly run in mock mode")
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not open browser automatically"
    )
    args = parser.parse_args(argv)

    backend_to_use, model_path = _resolve_backend_and_model(
        backend_arg="mock" if args.mock else "auto",
        use_mock=bool(args.mock),
        model_arg=args.model,
        json_out=False,
    )
    env = os.environ.copy()
    env["MODEL_BACKEND"] = backend_to_use
    if model_path:
        env["T2S_MODEL_PATH"] = model_path
        env["MODEL_PATH"] = model_path
    if args.db_dir:
        env["DB_DIR"] = str(Path(args.db_dir).expanduser().resolve())
    elif "DB_DIR" not in env:
        repo_root = get_repo_root()
        if repo_root and (repo_root / "db" / "seeds").is_dir():
            env["DB_DIR"] = str(repo_root / "db" / "seeds")

    if args.host in ("127.0.0.1", "localhost", "::1") and "API_KEY" not in env:
        env.setdefault("DISABLE_AUTH", "true")

    url = f"http://{args.host}:{args.port}"
    print(f"\n  Starting Text-to-SQL Web UI at {url} (backend={backend_to_use})...")
    print("  Press Ctrl+C to stop.\n")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "t2s.serving.app:app",
            "--host",
            args.host,
            "--port",
            str(args.port),
        ],
        env=env,
    )
    return int(proc.returncode)


def build_parser() -> argparse.ArgumentParser:
    """Create top-level `t2s` argument parser (supports interactive mode & Phase 1 flags)."""
    epilog = (
        "Commands:\n"
        "  t2s                          Start guided interactive assistant\n"
        '  t2s ask "question" --db X    Ask one question and print table/JSON\n'
        "  t2s ui                       Launch the local Web UI (http://127.0.0.1:8000)\n"
        "  t2s connect <path-or-url>    Save a database connection\n"
        "  t2s connections              List saved connections\n"
        "  t2s use <name>               Switch active connection\n"
        "  t2s schema [--db X]          Show tables, columns, row counts, and FKs\n"
        "  t2s doctor                   Check Python, model weights, and DB access\n"
    )
    parser = argparse.ArgumentParser(
        prog="t2s",
        description="Text-to-SQL Assistant CLI — Query databases in plain English.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    db_group = parser.add_mutually_exclusive_group()
    db_group.add_argument(
        "--db", metavar="FILE", help="Path to a SQLite database or connection name"
    )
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
        "--allow-writes",
        action="store_true",
        help="Enable confirmed, transactional INSERT/UPDATE/DELETE operations",
    )
    parser.add_argument(
        "--experimental-llm-writes",
        action="store_true",
        help="Experimental: let LLM propose DML before AST validation and preview",
    )
    parser.add_argument(
        "--followup-strategy",
        default="prior_sql",
        choices=["prior_sql", "rule_based", "llm_rewrite"],
        help="Follow-up rewrite strategy for interactive sessions (default: prior_sql)",
    )
    parser.add_argument(
        "--debug", action="store_true", help="Print full tracebacks on unexpected errors"
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Run the `t2s` CLI entrypoint cleanly with friendly error messages."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    debug_mode = "--debug" in args_list
    clean_args = [a for a in args_list if a != "--debug"] if debug_mode else args_list

    try:
        if clean_args and clean_args[0] in SUBCOMMANDS:
            sub = clean_args[0]
            rest = clean_args[1:]
            if sub == "connect":
                return _handle_connect(rest)
            if sub == "connections":
                return _handle_connections(rest)
            if sub == "use":
                return _handle_use(rest)
            if sub == "schema":
                return _handle_schema(rest)
            if sub == "doctor":
                return _handle_doctor(rest)
            if sub == "ask":
                return _handle_ask(rest)
            if sub in ("ui", "serve"):
                return _handle_ui(rest)

        parser = build_parser()
        args = parser.parse_args(args_list)

        if args.validate:
            _validate_mode(args.validate)
            return 0

        interactive_onboarding = (
            not args.question and not args.list_tables and not args.db and not args.db_dir
        )
        target = _resolve_target_connection(
            args.db,
            args.db_dir,
            args.db_id,
            interactive_onboarding=interactive_onboarding,
        )

        if args.list_tables:
            if target.resolved_db is not None and target.adapter.dialect == "sqlite":
                render_schema_details(target.resolved_db.path, target.db_id)
            else:
                render_schema_model(target.adapter.introspect_schema(), target.db_id)
            return 0

        backend_to_use, model_path = _resolve_backend_and_model(
            backend_arg=args.backend,
            use_mock=bool(args.mock),
            model_arg=args.model,
            json_out=bool(args.json),
        )
        svc = _build_service(target.resolved_db, target.db_dir, backend_to_use, model_path)
        allow_writes = bool(args.allow_writes) or target.saved_allow_writes

        if args.question:
            wc = WriteCoordinator(
                db_path=target.resolved_db.path if target.resolved_db else None,
                db_id=target.db_id,
                service=svc,
                allow_writes=allow_writes,
                experimental_llm_writes=bool(args.experimental_llm_writes),
                adapter=target.adapter,
            )
            write_res = wc.handle_text_request(args.question)
            if write_res is not None:
                return 0 if write_res.get("status") != "disabled" else 1
            result = svc.process_query_with_adapter(
                adapter=target.adapter,
                question=args.question,
                include_sample_rows=False,
                enable_consensus=bool(args.consensus),
                n_samples=args.n_samples,
            )
            _print_result(
                result,
                is_mock=svc.is_mock,
                json_out=bool(args.json),
                interactive_pager=False,
            )
            return 0

        run_interactive_repl(
            svc=svc,
            resolved_db=target.resolved_db,
            consensus=bool(args.consensus),
            n_samples=args.n_samples,
            followup_strategy=args.followup_strategy,
            allow_writes=allow_writes,
            experimental_llm_writes=bool(args.experimental_llm_writes),
            adapter=target.adapter,
        )
        return 0

    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 0
    except (DatabaseError, BackendLoadError, FileNotFoundError, ValueError, KeyError) as exc:
        if debug_mode:
            traceback.print_exc()
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if debug_mode:
            traceback.print_exc()
        else:
            print(
                f"[ERROR] {exc}\nHint: Re-run with --debug for the full traceback.",
                file=sys.stderr,
            )
        return 1


def _unused_io_keep() -> type[io.StringIO]:
    return io.StringIO


if __name__ == "__main__":
    raise SystemExit(main())
