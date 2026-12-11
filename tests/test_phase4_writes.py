"""Phase 4 unit and integration tests for safe transactional writes, guards, and backups."""

import shutil
import sqlite3
from pathlib import Path
from typing import List

import pytest

from t2s.cli.main import run_interactive_repl
from t2s.db.resolve import resolve_database
from t2s.safety.executor import SafeSQLExecutor
from t2s.safety.policy import SafetyPolicy
from t2s.safety.validator import SQLValidator
from t2s.serving.service import Text2SQLService
from t2s.write.audit import WriteAuditLogger
from t2s.write.backup import list_backups
from t2s.write.coordinator import WRITES_DISABLED_MESSAGE
from t2s.write.intent import classify_write_intent, inspect_sqlite_schema
from t2s.write.planner import (
    WritePlan,
    WriteValidationError,
    build_parameterized_sql,
    validate_write_sql,
)


@pytest.fixture
def chinook_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    src = Path("db/seeds/chinook.sqlite")
    dst = tmp_path / "chinook_copy.sqlite"
    shutil.copyfile(src, dst)
    backup_dir = tmp_path / "backups"
    monkeypatch.setenv("T2S_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("WRITE_AUDIT_DB_PATH", str(tmp_path / "write_audit.db"))
    return dst


def test_intent_classifier_and_ddl_refusal(chinook_copy: Path) -> None:
    schema = inspect_sqlite_schema(chinook_copy)

    ins = classify_write_intent("add a new artist named Test Band", schema)
    assert ins.kind == "insert"
    assert ins.table == "Artist"
    assert ins.extracted_values["Name"] == "Test Band"

    upd = classify_write_intent("change the name of that artist to Test Band II", schema)
    assert upd.kind == "update"
    assert upd.table == "Artist"
    assert upd.extracted_values["Name"] == "Test Band II"

    dele = classify_write_intent("delete all artists", schema)
    assert dele.kind == "delete"
    assert dele.table == "Artist"
    assert dele.is_unfiltered_all is True

    ddl = classify_write_intent("drop table Artist", schema)
    assert ddl.kind == "ddl_refused"
    assert "DROP" in (ddl.refusal_reason or "")


def test_statement_builder_parameterizes_sql_injection(chinook_copy: Path) -> None:
    schema = inspect_sqlite_schema(chinook_copy)
    evil = "'; DROP TABLE Artist;--"
    plan = WritePlan(operation="INSERT", table="Artist", values={"Name": evil})
    sql, params = build_parameterized_sql(plan, schema)

    assert "?" in sql
    assert "DROP TABLE" not in sql
    assert params == [evil]
    validate_write_sql(sql, "INSERT", schema, SafetyPolicy.load())


def test_guards_refuse_no_where_and_denied_targets(chinook_copy: Path) -> None:
    schema = inspect_sqlite_schema(chinook_copy)
    policy = SafetyPolicy.load()

    with pytest.raises(WriteValidationError, match="without confirmed primary-key WHERE"):
        build_parameterized_sql(
            WritePlan(operation="DELETE", table="Artist", allow_unfiltered=False), schema
        )

    with pytest.raises(WriteValidationError, match="without a WHERE"):
        validate_write_sql("DELETE FROM Artist;", "DELETE", schema, policy, allow_unfiltered=False)

    with pytest.raises(WriteValidationError, match="multiple statements|one statement"):
        validate_write_sql(
            "DELETE FROM Artist WHERE ArtistId = 1; DROP TABLE Artist;", "DELETE", schema, policy
        )

    with pytest.raises(WriteValidationError, match="denied"):
        validate_write_sql("DELETE FROM sqlite_master WHERE 1=1;", "DELETE", schema, policy)


def test_writes_disabled_by_default_and_read_path_blocks_dml(chinook_copy: Path) -> None:
    resolved = resolve_database(str(chinook_copy))
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(chinook_copy.parent))
    svc.db_registry.register_db_file(str(resolved.path), db_id=resolved.db_id)

    outputs: List[str] = []
    cmds = iter(["add a new artist named Blocked Band", "/exit"])
    run_interactive_repl(
        svc=svc,
        resolved_db=resolved,
        allow_writes=False,
        input_fn=lambda _: next(cmds),
        print_fn=outputs.append,
    )
    assert WRITES_DISABLED_MESSAGE in "\n".join(outputs)

    # Confirm read-only executor + AST validator still reject DML
    assert SQLValidator().validate("DELETE FROM Artist WHERE ArtistId = 1;").allowed is False
    exec_res = SafeSQLExecutor().execute_read_only(
        str(chinook_copy), "DELETE FROM Artist WHERE ArtistId = 1;"
    )
    assert exec_res.success is False


def test_full_write_acceptance_transcript_and_undo(chinook_copy: Path, monkeypatch) -> None:
    resolved = resolve_database(str(chinook_copy))
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(chinook_copy.parent))
    svc.db_registry.register_db_file(str(resolved.path), db_id=resolved.db_id)

    def fake_gen(prompts):
        q = prompts[0][-1]["content"]
        if "Band" in q:
            return [
                {
                    "text": "SELECT ArtistId, Name FROM Artist WHERE Name LIKE '%Test Band%';",
                    "latency_ms": 1.0,
                    "tokens": 5,
                }
            ]
        return [{"text": "SELECT 1;", "latency_ms": 1.0, "tokens": 2}]

    monkeypatch.setattr(svc.backend, "generate", fake_gen)

    # 1. Insert Test Band (confirm Y + y)
    # 2. Update that artist to Test Band II (decline first 'n', then apply 'y')
    # 3. Delete all artists (type wrong confirmation -> cancelled, no rows lost)
    # 4. /undo -> restore snapshot -> Test Band II vanishes!
    cmds = iter(
        [
            "add a new artist named Test Band",
            "y",  # Confirm detected values
            "y",  # Apply INSERT
            "change the name of that artist to Test Band II",
            "n",  # Reject UPDATE first -> rollback
            "change the name of that artist to Test Band II",
            "y",  # Apply UPDATE
            "delete all artists",
            "WRONG_NAME",  # Does not match 'Artist' -> cancelled
            "/undo",
            "y",  # Confirm restore
            "/exit",
        ]
    )
    outputs: List[str] = []
    run_interactive_repl(
        svc=svc,
        resolved_db=resolved,
        allow_writes=True,
        input_fn=lambda _: next(cmds),
        print_fn=outputs.append,
    )
    transcript = "\n".join(outputs)
    assert "Table: Artist. Detected: Name = 'Test Band'." in transcript
    assert "1 row(s) will be affected." in transcript
    assert "Done. (/undo to revert)" in transcript
    assert "Rolled back — no changes made." in transcript
    assert "Matched 1 row(s) in Artist" in transcript
    assert "Refused without a filter." in transcript
    assert "Restored database from" in transcript

    # Verify DB returned cleanly to original state (275 artists, no Test Band)
    conn = sqlite3.connect(chinook_copy)
    cnt = conn.execute("SELECT COUNT(*) FROM Artist;").fetchone()[0]
    tb = conn.execute("SELECT COUNT(*) FROM Artist WHERE Name LIKE 'Test Band%';").fetchone()[0]
    conn.close()
    assert cnt == 275
    assert tb == 0

    # Verify audit log recorded committed and rolled_back entries
    audit_conn = sqlite3.connect(WriteAuditLogger().db_path)
    statuses = [r[0] for r in audit_conn.execute("SELECT status FROM write_audit_logs;").fetchall()]
    audit_conn.close()
    assert "committed" in statuses
    assert "rolled_back" in statuses
    assert "refused_unfiltered" in statuses
    assert len(list_backups(chinook_copy)) == 0  # restored snapshot removed after restore


def test_rollback_on_foreign_key_error(chinook_copy: Path) -> None:
    resolved = resolve_database(str(chinook_copy))
    svc = Text2SQLService(backend_name="mock", db_base_dir=str(chinook_copy.parent))
    svc.db_registry.register_db_file(str(resolved.path), db_id=resolved.db_id)

    # Attempt inserting an Album referencing non-existent ArtistId 999999
    cmds = iter(
        [
            "add a new album with Title = 'Orphan Album' and ArtistId = 999999",
            "y",
            "/exit",
        ]
    )
    outputs: List[str] = []
    run_interactive_repl(
        svc=svc,
        resolved_db=resolved,
        allow_writes=True,
        input_fn=lambda _: next(cmds),
        print_fn=outputs.append,
    )
    assert "Foreign key 'ArtistId=999999' does not exist" in "\n".join(outputs)
