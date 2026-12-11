"""Tests for Phase 5: rotating audit log redaction and production Docker/Caddy configs."""

from pathlib import Path

import yaml

from t2s.serving.audit import AuditLogger, sanitize_audit_text


def test_audit_logger_redacts_secrets_and_writes_rotating_jsonl(tmp_path: Path) -> None:
    db_p = tmp_path / "audit.db"
    jsonl_p = tmp_path / "audit_events.jsonl"
    logger = AuditLogger(db_path=str(db_p), jsonl_path=str(jsonl_p))

    secret = "sk-my-secret-openai-token-99999"
    dsn = "postgresql://user:SecretDbPw@db.internal:5432/prod"
    assert secret not in sanitize_audit_text(f"Bearer {secret} and {dsn}")
    assert "SecretDbPw" not in sanitize_audit_text(dsn)

    logger.log_query(
        request_id="req-1",
        api_key="prod-query-key-0123456789abcdef0123456789",
        db_id="chinook",
        question=f"Query using {dsn} and {secret}",
        generated_sql="SELECT COUNT(*) FROM Artist;",
        allowed=True,
        reasons=[],
        row_count=1,
        retried=False,
        execution_time_ms=12.5,
    )
    txt = jsonl_p.read_text(encoding="utf-8")
    assert "req-1" in txt
    assert secret not in txt
    assert "SecretDbPw" not in txt
    assert "prod-query-key" not in txt


def test_production_compose_and_caddyfile_structure() -> None:
    compose = yaml.safe_load(Path("docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert set(services.keys()) == {"proxy", "api", "llm-gpu", "llm-cpu"}

    # Only proxy publishes host ports (80/443); api and llm are internal only
    assert services["proxy"]["ports"] == ["80:80", "443:443"]
    assert "ports" not in services["api"]
    assert "ports" not in services["llm-gpu"]
    assert "ports" not in services["llm-cpu"]
    assert services["api"]["read_only"] is True
    assert services["api"]["cap_drop"] == ["ALL"]

    caddy = Path("deploy/Caddyfile").read_text(encoding="utf-8")
    for hdr in (
        "Strict-Transport-Security",
        "Content-Security-Policy",
        "X-Frame-Options",
        "X-Content-Type-Options",
        "Referrer-Policy",
        "-Server",
    ):
        assert hdr in caddy, f"Missing security header in Caddyfile: {hdr}"
