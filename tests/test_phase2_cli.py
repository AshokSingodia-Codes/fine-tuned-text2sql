"""Phase 2 tests for non-technical CLI experience, config store, paging, suggestions, and doctor."""

import sqlite3
from pathlib import Path
from typing import List

import pytest

from t2s.cli.config_store import (
    add_or_update_connection,
    load_config,
    strip_password_from_url,
)
from t2s.cli.display import format_friendly_block_reasons, render_table
from t2s.cli.doctor import run_doctor
from t2s.cli.main import main as cli_main
from t2s.cli.main import run_interactive_repl
from t2s.cli.suggestions import suggest_questions_for_sqlite
from t2s.db.resolve import resolve_database
from t2s.serving.service import Text2SQLService


@pytest.fixture
def sample_paged_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "company data.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, salary REAL);")
    rows = [(i, f"emp_{i}", 50000.0 + i * 100) for i in range(1, 36)]
    conn.executemany("INSERT INTO employees VALUES (?, ?, ?);", rows)
    conn.execute(
        "CREATE TABLE departments (dept_id INTEGER PRIMARY KEY, lead_id INTEGER, "
        "FOREIGN KEY (lead_id) REFERENCES employees(id));"
    )
    conn.execute("INSERT INTO departments VALUES (1, 1);")
    conn.commit()
    conn.close()
    return db_file


def test_config_store_never_persists_passwords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    monkeypatch.setenv("T2S_CONFIG_PATH", str(cfg))

    clean_url, had_pw = strip_password_from_url(
        "postgresql://alice:SuperSecret123@dbhost:5432/prod"
    )
    assert had_pw is True
    assert "SuperSecret123" not in clean_url
    assert clean_url == "postgresql://alice@dbhost:5432/prod"

    saved, stripped = add_or_update_connection(
        "postgresql://alice:MyPass99@localhost:5432/appdb",
        name="prod_pg",
        password_env="PG_PASS",
    )
    assert stripped is True
    assert saved.dialect == "postgresql"
    raw_text = cfg.read_text(encoding="utf-8")
    assert "MyPass99" not in raw_text
    assert 'password_env = "PG_PASS"' in raw_text

    active, conns = load_config()
    assert active == "prod_pg"
    assert conns["prod_pg"].target == "postgresql://alice@localhost:5432/appdb"


def test_schema_based_suggestions_require_no_llm(sample_paged_db: Path) -> None:
    qs = suggest_questions_for_sqlite(sample_paged_db, limit=3)
    assert len(qs) == 3
    assert any("departments" in q or "employees" in q for q in qs)


def test_friendly_block_messages() -> None:
    reasons = [
        "Root query type 'drop' is not allowed",
        "Forbidden statement/keyword detected: DROP",
    ]
    friendly = format_friendly_block_reasons(reasons)
    assert friendly == ["That looks like a change to your data; use a write request (see /help)."]


def test_render_table_paging_and_cap_message() -> None:
    outputs: List[str] = []
    prompts: List[str] = []
    inputs = iter([""])  # Press Enter to view second page

    render_table(
        columns=["id", "name"],
        rows=[[i, f"row_{i}"] for i in range(1, 31)],
        row_count=30,
        truncated=True,
        page_size=25,
        interactive_pager=True,
        input_fn=lambda p: prompts.append(p) or next(inputs),
        print_fn=outputs.append,
    )
    full = "\n".join(outputs)
    assert len(prompts) == 1
    assert "More (showing 25 of 30 rows)" in prompts[0]
    assert "row_1" in full and "row_30" in full
    assert "Showing first 100 rows; add a filter or ask for a count." in full


def test_cli_connect_use_schema_ask_flow(
    sample_paged_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("T2S_CONFIG_PATH", str(tmp_path / "cfg.toml"))

    assert cli_main(["connect", str(sample_paged_db), "--name", "corp"]) == 0
    assert cli_main(["connections"]) == 0
    assert cli_main(["use", "corp"]) == 0
    assert cli_main(["schema"]) == 0
    assert cli_main(["ask", "Count employees", "--mock", "--json"]) == 0

    out = capsys.readouterr().out
    assert "corp" in out
    assert "employees" in out
    assert "SELECT 1;" in out


def test_scripted_repl_connect_schema_ask_paging_exit(
    sample_paged_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved = resolve_database(str(sample_paged_db))
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(sample_paged_db.parent))
    svc.db_registry.register_db_file(str(resolved.path), db_id=resolved.db_id)

    # Return 30 rows so the interactive pager triggers
    monkeypatch.setattr(
        svc.backend,
        "generate",
        lambda prompts: [
            {"text": "SELECT id, name FROM employees;", "latency_ms": 1.0, "tokens": 5}
        ],
    )

    commands = iter(
        [
            "/help",
            "/schema",
            "List all employees",
            "",  # advance pager from row 25 to 35
            "/sql",
            "/sql off",
            "/history",
            "/clear",
            "/exit",
        ]
    )
    outputs: List[str] = []
    run_interactive_repl(
        svc=svc,
        resolved_db=resolved,
        input_fn=lambda prompt: next(commands),
        print_fn=outputs.append,
    )
    transcript = "\n".join(outputs)
    assert "Slash Commands:" in transcript
    assert "Table: employees  (35 rows)" in transcript
    assert "-- More (showing 25 of 35 rows)" in "\n".join(outputs) or "emp_35" in transcript
    assert "Last SQL:" in transcript
    assert "Auto-display of SQL turned OFF." in transcript
    assert "Conversation history cleared." in transcript
    assert "Goodbye." in transcript


def test_doctor_reports_checks(sample_paged_db: Path) -> None:
    lines: List[str] = []
    rc = run_doctor(db_target=str(sample_paged_db), print_fn=lines.append)
    out = "\n".join(lines)
    assert "Text-to-SQL Doctor" in out
    assert "Python >= 3.11" in out
    assert "Database access" in out
    assert rc in (0, 1)
