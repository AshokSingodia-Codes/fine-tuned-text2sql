"""Unit & local HTTP server tests for Phase 2: hardened openai_compat backend."""

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple

import pytest
from fastapi.testclient import TestClient

from t2s.cli.doctor import run_doctor
from t2s.gen.backends import OpenAICompatBackend, UpstreamServiceError, redact_secret
from t2s.serving.service import Text2SQLService


def _start_fake_openai_server(state: Dict[str, Any]) -> Tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.endswith("/models"):
                if state.get("models_status", 200) != 200:
                    self.send_response(state["models_status"])
                    self.end_headers()
                    return
                body = json.dumps({"object": "list", "data": [{"id": "apache-sql-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if self.path.endswith("/chat/completions"):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                state["last_auth"] = self.headers.get("Authorization", "")
                state["last_payload"] = json.loads(raw) if raw else {}
                state["calls"] = state.get("calls", 0) + 1

                if state.get("sleep_sec", 0) > 0:
                    time.sleep(state["sleep_sec"])

                fail_first = state.get("fail_first", 0)
                if state["calls"] <= fail_first:
                    self.send_response(state.get("fail_status", 503))
                    self.end_headers()
                    return

                reply = state.get("reply_sql", "SELECT COUNT(*) FROM Artist;")
                body = json.dumps(
                    {
                        "choices": [{"message": {"content": reply}}],
                        "usage": {"completion_tokens": 6},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def test_openai_compat_env_wiring_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    state: Dict[str, Any] = {"fail_first": 1, "fail_status": 503}
    srv, port = _start_fake_openai_server(state)
    try:
        secret = "sk-test-super-secret-value-987654"
        monkeypatch.setenv("OPENAI_API_BASE", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv("OPENAI_MODEL", "apache2-sql-7b")
        monkeypatch.setenv("OPENAI_API_KEY", secret)
        monkeypatch.setenv("OPENAI_TIMEOUT", "5.0")

        svc = Text2SQLService(backend_name="openai_compat", db_base_dir="db/seeds")
        assert isinstance(svc.backend, OpenAICompatBackend)
        assert svc.backend.model == "apache2-sql-7b"
        assert svc.backend.timeout == 5.0
        assert svc.is_upstream_ready() is True

        out = svc.backend.generate([[{"role": "user", "content": "Count artists"}]])
        assert out[0]["text"] == "SELECT COUNT(*) FROM Artist;"
        assert state["calls"] == 2  # 1st failed 503 -> retried -> succeeded
        assert state["last_payload"]["model"] == "apache2-sql-7b"
        assert state["last_auth"] == f"Bearer {secret}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_openai_compat_timeout_and_key_redaction(caplog: pytest.LogCaptureFixture) -> None:
    state: Dict[str, Any] = {"sleep_sec": 0.4}
    srv, port = _start_fake_openai_server(state)
    secret = "sk-redact-me-1234567890"
    try:
        backend = OpenAICompatBackend(
            api_base=f"http://127.0.0.1:{port}/v1",
            api_key=secret,
            model="test-m",
            timeout=0.05,
            max_retries=1,
            backoff_base=0.01,
        )
        with caplog.at_level(logging.WARNING):
            with pytest.raises(UpstreamServiceError) as exc_info:
                backend.generate([[{"role": "user", "content": "hi"}]])
        assert secret not in str(exc_info.value)
        assert secret not in caplog.text
        assert (
            redact_secret(f"Authorization Bearer {secret}", secret)
            == "Authorization Bearer [REDACTED]"
        )
    finally:
        srv.shutdown()
        srv.server_close()


def test_ready_and_doctor_and_503_when_upstream_down(monkeypatch: pytest.MonkeyPatch) -> None:
    import t2s.serving.app as app_mod

    state: Dict[str, Any] = {"models_status": 503, "fail_first": 5, "fail_status": 503}
    srv, port = _start_fake_openai_server(state)
    try:
        monkeypatch.setenv("MODEL_BACKEND", "openai_compat")
        monkeypatch.setenv("OPENAI_API_BASE", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv("OPENAI_MODEL", "apache-model")

        # doctor fails cleanly when /v1/models returns 503
        lines = []
        rc = run_doctor(db_target="db/seeds/chinook.sqlite", print_fn=lines.append)
        assert rc == 1
        assert any("Upstream LLM (/models)" in ln for ln in lines)

        # /ready -> 503, /health -> 200, /v1/query -> 503 (never 500)
        down_backend = OpenAICompatBackend(
            api_base=f"http://127.0.0.1:{port}/v1",
            model="apache-model",
            timeout=1.0,
            max_retries=0,
        )
        monkeypatch.setattr(app_mod.service, "backend", down_backend)
        monkeypatch.setenv("DISABLE_AUTH", "true")
        client = TestClient(app_mod.app)

        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503
        qres = client.post("/v1/query", json={"db_id": "chinook", "question": "How many artists?"})
        assert qres.status_code == 503

        # Recover upstream -> /ready returns 200
        state["models_status"] = 200
        assert client.get("/ready").status_code == 200
        assert run_doctor(db_target="db/seeds/chinook.sqlite", print_fn=lambda _: None) == 0
    finally:
        srv.shutdown()
        srv.server_close()
