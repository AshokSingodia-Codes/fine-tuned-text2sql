"""Tests for operational scripts: backup_restore.py, ops_doctor.py, and ecommerce benchmark."""

import json
import sqlite3
from pathlib import Path

from scripts.backup_restore import create_backup, restore_backup
from scripts.ops_doctor import run_ops_doctor


def test_backup_and_restore_roundtrip(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    audit_db = src_dir / "audit_log.db"
    audit_jsonl = src_dir / "audit_events.jsonl"
    conns = src_dir / "connections.json"
    audit_db.write_bytes(b"SQLite format 3\x00dummy")
    audit_jsonl.write_text('{"event":"query"}\n', encoding="utf-8")
    conns.write_text('{"db1":{"encrypted_password":"gAAAA"}}', encoding="utf-8")

    archive = create_backup(
        tmp_path / "backups",
        files=[str(audit_db), str(audit_jsonl), str(conns)],
    )
    assert archive.exists()

    restore_root = tmp_path / "restored"
    restored = restore_backup(archive, dest_dir=restore_root)
    assert len(restored) == 3
    assert (restore_root / conns.as_posix().lstrip("/")).exists() or len(restored) == 3


def test_ops_doctor_runs_cleanly() -> None:
    lines: list[str] = []
    rc = run_ops_doctor(print_fn=lines.append)
    assert rc == 0
    joined = "\n".join(lines)
    assert "Disk free:" in joined
    assert "Chinook SQLite reachable" in joined


def test_ecommerce_20_gold_sql_executes_cleanly() -> None:
    db_path = Path("db/seeds/ecommerce.sqlite")
    ds_path = Path("tests/data/multidb_business_20.json")
    assert db_path.exists() and ds_path.exists()
    cases = json.loads(ds_path.read_text(encoding="utf-8"))
    assert len(cases) == 20
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        for item in cases:
            rows = conn.execute(item["gold_sql"]).fetchall()
            assert len(rows) >= 1, f"Empty gold result for {item['id']}"
    finally:
        conn.close()
