"""Tests verifying Phase 1 foundations: honest backend errors, DB resolution, mock banner, CLI."""

import json
import sqlite3
from pathlib import Path

import pytest

from t2s.cli.main import MOCK_BANNER
from t2s.cli.main import main as cli_main
from t2s.db.resolve import DatabaseError, resolve_database
from t2s.gen.model_resolver import BackendLoadError, resolve_model_path
from t2s.serving.service import Text2SQLService


def test_missing_model_never_falls_back_to_mock(tmp_path: Path) -> None:
    missing = str(tmp_path / "does_not_exist.gguf")
    with pytest.raises(BackendLoadError):
        Text2SQLService(backend_name="llama_cpp", model_path=missing)


def test_auto_backend_without_model_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("T2S_MODEL_PATH", raising=False)
    monkeypatch.delenv("MODEL_PATH", raising=False)
    monkeypatch.setattr("t2s.gen.model_resolver.get_user_models_dir", lambda: tmp_path / "u")
    monkeypatch.setattr("t2s.gen.model_resolver.get_repo_root", lambda: tmp_path / "r")
    with pytest.raises(BackendLoadError):
        Text2SQLService(backend_name="auto")


def test_resolve_model_path_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_model = tmp_path / "env_model.gguf"
    env_model.write_bytes(b"GGUF")
    cli_model = tmp_path / "cli_model.gguf"
    cli_model.write_bytes(b"GGUF")

    monkeypatch.setenv("T2S_MODEL_PATH", str(env_model))
    assert resolve_model_path(cli_model=str(cli_model)) == cli_model.resolve()
    assert resolve_model_path(cli_model=None) == env_model.resolve()


@pytest.mark.parametrize("ext", [".sqlite", ".sqlite3", ".db", ".db3"])
def test_resolve_database_handles_extensions_and_spaces(tmp_path: Path, ext: str) -> None:
    db_file = tmp_path / f"my test data{ext}"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT);")
    conn.execute("INSERT INTO items VALUES (1, 'alpha');")
    conn.commit()
    conn.close()

    resolved = resolve_database(str(db_file))
    assert resolved.path == db_file.resolve()
    assert resolved.db_id == "my test data"
    assert resolved.tables == ["items"]


def test_resolve_database_rejects_bad_files(tmp_path: Path) -> None:
    with pytest.raises(DatabaseError):
        resolve_database(str(tmp_path / "missing.db"))

    not_sqlite = tmp_path / "fake.db"
    not_sqlite.write_text("not a sqlite file", encoding="utf-8")
    with pytest.raises(DatabaseError, match="not a valid SQLite3 database"):
        resolve_database(str(not_sqlite))

    empty_db = tmp_path / "empty.sqlite3"
    conn = sqlite3.connect(empty_db)
    conn.execute("CREATE TABLE temp_drop (x INT);")
    conn.execute("DROP TABLE temp_drop;")
    conn.commit()
    conn.close()
    with pytest.raises(DatabaseError, match="contains no tables"):
        resolve_database(str(empty_db))


def test_cli_mock_banner_and_no_consensus_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_file = tmp_path / "my sample.sqlite3"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE widgets (id INT PRIMARY KEY, name TEXT);")
    conn.execute("INSERT INTO widgets VALUES (1, 'gear');")
    conn.commit()
    conn.close()

    rc = cli_main(["--db", str(db_file), "--mock", "--question", "Count widgets"])
    assert rc == 0
    out = capsys.readouterr().out
    assert MOCK_BANNER in out
    assert "Consensus: 1/1 agreed" not in out


def test_cli_json_omits_fake_consensus_score(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_file = tmp_path / "sample.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE widgets (id INT PRIMARY KEY);")
    conn.commit()
    conn.close()

    rc = cli_main(["--db", str(db_file), "--mock", "--question", "SELECT 1", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["consensus_score"] is None
    assert payload["mock_warning"] == MOCK_BANNER


def test_cli_missing_db_friendly_error_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli_main(["--db", str(tmp_path / "missing.db"), "--mock", "-q", "hi"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "[ERROR]" in err
    assert "Traceback" not in err
