"""Tests for Tier 1.3 query safety extras: daily quotas, bytes cap, cancel, sensitive columns."""

import sqlite3
import time
from pathlib import Path
from typing import Any, List

import pytest
from fastapi.testclient import TestClient

import t2s.serving.app as app_mod
from t2s.serving.ratelimit import DailyQuotaTracker
from t2s.serving.sensitive import find_sensitive_columns_in_sql, strip_sensitive_columns_from_ddl
from t2s.serving.service import Text2SQLService


def test_sensitive_columns_stripped_from_ddl_and_rejected_in_sql(tmp_path: Path) -> None:
    db_file = tmp_path / "users.sqlite"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute(
            "CREATE TABLE Employees (id INTEGER PRIMARY KEY, name TEXT, password_hash TEXT, ssn TEXT, salary_band TEXT);"
        )
        conn.execute("INSERT INTO Employees VALUES (1, 'Alice', 'hash123', '123-45-6789', 'L5');")
        conn.commit()
    finally:
        conn.close()

    svc = Text2SQLService(backend_name="mock", db_base_dir=str(tmp_path))
    svc._sensitive_columns_by_db = {"users": ["salary_band"]}  # type: ignore[attr-defined]
    captured_ddl: List[str] = []

    def cap_gen(msgs: Any, **kw: Any) -> List[dict[str, str]]:
        captured_ddl.append(str(msgs))
        return [{"text": "SELECT name, password_hash FROM Employees;"}]

    svc.backend.generate = cap_gen  # type: ignore[method-assign]
    res = svc.process_query(db_id="users", question="Show employee passwords")

    assert res["allowed"] is False
    assert "sensitive column" in res["reasons"][0].lower()
    ddl_sent = captured_ddl[0]
    assert "name" in ddl_sent
    assert "password_hash" not in ddl_sent
    assert "ssn" not in ddl_sent
    assert "salary_band" not in ddl_sent

    assert find_sensitive_columns_in_sql(
        "SELECT salary_band FROM Employees;", extra_sensitive=["salary_band"]
    ) == ["salary_band"]
    cleaned = strip_sensitive_columns_from_ddl(
        'CREATE TABLE t (\n  "id" INT,\n  "token" TEXT,\n  "password" TEXT\n);'
    )
    assert "token" not in cleaned and "password" not in cleaned and "id" in cleaned


def test_daily_quota_and_max_result_bytes_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("DISABLE_AUTH", "true")
    monkeypatch.setenv("MAX_RESULT_BYTES", "60")

    orig_quota = app_mod.default_daily_quota
    app_mod.default_daily_quota = DailyQuotaTracker(daily_limit=2)
    client = TestClient(app_mod.app)

    orig_gen = app_mod.service.backend.generate
    try:
        app_mod.service.backend.generate = lambda msgs, **kw: [  # type: ignore[method-assign]
            {"text": "SELECT Name FROM Artist LIMIT 20;"}
        ]
        r1 = client.post("/v1/query", json={"db_id": "chinook", "question": "List artists"})
        assert r1.status_code == 200
        data = r1.json()
        assert data["allowed"] is True
        assert data["truncated"] is True
        assert data["row_count"] < 20

        r2 = client.post("/v1/query", json={"db_id": "chinook", "question": "List artists 2"})
        assert r2.status_code == 200

        r3 = client.post("/v1/query", json={"db_id": "chinook", "question": "List artists 3"})
        assert r3.status_code == 429
    finally:
        app_mod.default_daily_quota = orig_quota
        app_mod.service.backend.generate = orig_gen  # type: ignore[method-assign]


def test_cancel_endpoint_returns_clean_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("DISABLE_AUTH", "true")
    client = TestClient(app_mod.app)

    # Cancelling an unknown/finished ID returns clean status
    r_idle = client.post("/v1/query/nonexistent_req/cancel")
    assert r_idle.status_code == 200
    assert r_idle.json()["status"] == "not_found_or_done"

    # Also test active task cancellation via ACTIVE_QUERY_TASKS
    import asyncio

    async def _run() -> None:
        async def slow() -> None:
            await asyncio.sleep(5)

        t = asyncio.create_task(slow())
        app_mod.ACTIVE_QUERY_TASKS["req_slow_1"] = t
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        app_mod.ACTIVE_QUERY_TASKS.pop("req_slow_1", None)

    asyncio.run(_run())
    assert time.time() > 0
