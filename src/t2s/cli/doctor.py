"""Environment diagnostics command (`t2s doctor`)."""

import importlib
import sys
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from t2s.cli.config_store import load_config
from t2s.db.resolve import DatabaseError, resolve_database
from t2s.gen.model_resolver import (
    EXPECTED_GGUF_MIN_BYTES,
    get_llama_cpp_install_hint,
    get_model_download_hint,
    get_repo_root,
    resolve_model_path,
)


def run_doctor(
    db_target: Optional[str] = None,
    model_path: Optional[str] = None,
    print_fn: Callable[[str], None] = print,
) -> int:
    """Check Python, packages, GGUF weights, and DB access, printing fix-it commands."""
    checks: List[Tuple[str, bool, str, str]] = []

    # 1. Python version
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 11)
    checks.append(
        (
            "Python >= 3.11",
            py_ok,
            f"Python {py_ver}",
            "Install Python 3.11 or 3.12 and recreate your virtual environment.",
        )
    )

    import os

    env_backend = os.getenv("MODEL_BACKEND", "auto").strip().lower()

    # 2. Core packages
    pkg_checks = [("sqlglot", "pip install sqlglot>=23.0.0")]
    if env_backend == "openai_compat":
        pkg_checks.append(("requests", "pip install requests>=2.31.0"))
    else:
        pkg_checks.extend(
            [
                ("huggingface_hub", "pip install huggingface_hub>=0.23.0"),
                ("llama_cpp", get_llama_cpp_install_hint()),
            ]
        )

    for mod, fix in pkg_checks:
        try:
            imported = importlib.import_module(mod)
            ver = getattr(imported, "__version__", "installed")
            checks.append((f"Package '{mod}'", True, str(ver), ""))
        except ImportError:
            checks.append((f"Package '{mod}'", False, "not installed", fix))

    # 3. Model backend check (openai_compat /v1/models probe OR local GGUF file)
    if env_backend == "openai_compat":
        from t2s.gen.backends import OpenAICompatBackend

        oa = OpenAICompatBackend()
        ok_up = oa.health_check(timeout=3.0)
        checks.append(
            (
                "Upstream LLM (/models)",
                ok_up,
                f"{oa.api_base} (model={oa.model})" if ok_up else f"unreachable at {oa.api_base}",
                f"Start vLLM or llama-server on {oa.api_base} or update OPENAI_API_BASE.",
            )
        )
    else:
        resolved_model: Optional[Path] = None
        try:
            resolved_model = resolve_model_path(cli_model=model_path)
        except Exception as exc:
            checks.append(("GGUF model file", False, str(exc), get_model_download_hint()))
        else:
            if resolved_model is not None:
                size_bytes = resolved_model.stat().st_size
                size_gb = size_bytes / (1024**3)
                ok = size_bytes >= EXPECTED_GGUF_MIN_BYTES
                checks.append(
                    (
                        "GGUF model file",
                        ok,
                        f"{resolved_model} ({size_gb:.2f} GB)",
                        ""
                        if ok
                        else f"File looks incomplete ({size_bytes} bytes). Re-download:\n    {get_model_download_hint()}",
                    )
                )
            else:
                checks.append(
                    (
                        "GGUF model file",
                        False,
                        "not found in T2S_MODEL_PATH, ~/.t2s/models/, or models/",
                        get_model_download_hint(),
                    )
                )

    # 4. Database access
    candidate_db = db_target
    active_conn_dialect = "sqlite"
    active_pw_env = ""
    if not candidate_db:
        active_name, conns = load_config()
        if active_name and active_name in conns:
            candidate_db = conns[active_name].target
            active_conn_dialect = conns[active_name].dialect
            active_pw_env = conns[active_name].password_env
        else:
            repo_root = get_repo_root()
            if repo_root and (repo_root / "db" / "seeds" / "chinook.sqlite").is_file():
                candidate_db = str(repo_root / "db" / "seeds" / "chinook.sqlite")

    if (
        candidate_db
        and "://" in candidate_db
        and active_conn_dialect in ("postgres", "postgresql", "mysql")
    ):
        extra = "postgres" if active_conn_dialect in ("postgres", "postgresql") else "mysql"
        try:
            import os

            from t2s.db.adapters.sqlalchemy_adapter import MySQLAdapter, PostgresAdapter

            pw = os.getenv(active_pw_env, "") if active_pw_env else None
            cls = (
                PostgresAdapter
                if active_conn_dialect in ("postgres", "postgresql")
                else MySQLAdapter
            )
            adapter = cls(url=candidate_db, password=pw or None)
            schema = adapter.introspect_schema()
            checks.append(
                (
                    "Database access",
                    True,
                    f"{candidate_db} ({active_conn_dialect}, {len(schema.tables)} tables)",
                    "",
                )
            )
        except Exception as exc:
            checks.append(
                (
                    "Database access",
                    False,
                    str(exc),
                    f'Install driver (`pip install ".[{extra}]"`) and check server/env credentials.',
                )
            )
    elif candidate_db:
        try:
            res_db = resolve_database(candidate_db)
            checks.append(
                (
                    "Database access",
                    True,
                    f"{res_db.path} ({len(res_db.tables)} tables)",
                    "",
                )
            )
        except DatabaseError as exc:
            checks.append(
                (
                    "Database access",
                    False,
                    str(exc),
                    "Connect a valid SQLite DB with: t2s connect /path/to/db.sqlite",
                )
            )
    else:
        checks.append(
            (
                "Database access",
                False,
                "no active or bundled database found",
                "Connect a database with: t2s connect /path/to/db.sqlite",
            )
        )

    print_fn("\n  Text-to-SQL Doctor")
    print_fn(f"  {'=' * 60}")
    failures = 0
    for label, ok, detail, fix in checks:
        tag = "[OK]  " if ok else "[FAIL]"
        print_fn(f"  {tag} {label:<22} {detail}")
        if not ok:
            failures += 1
            print_fn(f"         Fix: {fix}")
    print_fn("")
    return 0 if failures == 0 else 1
