"""Tests for Phase C: prompt-privacy guarantee (no row data sent) and ALLOW_EXTERNAL_MODEL guard."""

import sqlite3
from pathlib import Path
from typing import Any, List

import pytest

from t2s.gen.backends import OpenAICompatBackend
from t2s.serving.service import Text2SQLService


def test_prompt_contains_only_schema_never_row_data(tmp_path: Path) -> None:
    """Assert that neither initial generation nor repair prompts ever contain table row values."""
    db_file = tmp_path / "sensitive.sqlite"
    canary = "CANARY_SECRET_ROW_999111"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute("CREATE TABLE Customer (Id INTEGER PRIMARY KEY, SecretNote TEXT);")
        conn.execute("INSERT INTO Customer (Id, SecretNote) VALUES (1, ?);", (canary,))
        conn.commit()
    finally:
        conn.close()

    svc = Text2SQLService(backend_name="mock", db_base_dir=str(tmp_path))
    svc.enable_repair = True
    captured_prompts: List[Any] = []
    call_count = 0

    def capturing_generate(msgs: Any, **kw: Any) -> List[dict[str, str]]:
        nonlocal call_count
        captured_prompts.append(msgs)
        call_count += 1
        if call_count == 1:
            # Trigger an execution error on attempt 0 to also exercise the repair prompt path
            return [{"text": "SELECT NonExistentCol FROM Customer;"}]
        return [{"text": "SELECT SecretNote FROM Customer;"}]

    svc.backend.generate = capturing_generate  # type: ignore[method-assign]
    res = svc.process_query(db_id="sensitive", question="Show all notes", include_sample_rows=False)

    assert res["allowed"] is True
    assert res["row_count"] == 1
    assert res["rows"][0][0] == canary
    assert len(captured_prompts) == 2

    serialized = str(captured_prompts)
    assert "CREATE TABLE" in serialized
    assert canary not in serialized, "Row data must NEVER appear in model prompts!"


def test_external_model_blocked_by_default_and_allowed_with_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOW_EXTERNAL_MODEL", raising=False)

    # Loopback & internal Docker llm service allowed by default
    b_local = OpenAICompatBackend(api_base="http://127.0.0.1:8001/v1")
    assert b_local.api_base == "http://127.0.0.1:8001/v1"

    b_docker = OpenAICompatBackend(api_base="http://llm:8001/v1")
    assert b_docker.api_base == "http://llm:8001/v1"

    # External host blocked by default
    with pytest.raises(RuntimeError, match="ALLOW_EXTERNAL_MODEL=true"):
        OpenAICompatBackend(api_base="https://api.openai.com/v1")

    # Allowed when explicitly opted in
    monkeypatch.setenv("ALLOW_EXTERNAL_MODEL", "true")
    b_ext = OpenAICompatBackend(api_base="https://api.openai.com/v1")
    assert b_ext.api_base == "https://api.openai.com/v1"
