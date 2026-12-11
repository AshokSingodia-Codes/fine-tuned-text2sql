# Production Readiness Checklist

## Phase 0 – Baseline & Audit
- [x] Branch `prod-readiness` created from `main`
- [x] Baseline `pytest -q` (135 passed, 2 skipped), `ruff check .`, `ruff format --check`, `scan_secrets.py`, `check_phase2.py` recorded in `docs/BASELINE.md`

## Phase 1 – Repo Hygiene
- [x] Clutter evaluated/removed (`render.yaml` removed; ignore rules tightened for `results/smoke/`, `*.bin`, `*.pth`, `src/t2s.egg-info/`)
- [x] `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` present and consistent with `NOTICE`
- [x] Dependencies pinned in `requirements.txt`

## Phase 2 – Track A: `openai_compat` Hardening
- [x] `service.py` passes `api_base`, `model`, `api_key`, `timeout` from `OPENAI_API_BASE` / `OPENAI_MODEL` / `OPENAI_API_KEY` / `OPENAI_TIMEOUT`
- [x] Key redaction, bounded retries, upstream down → `503`
- [x] `/v1/models` probe in `t2s doctor` & `/ready`
- [x] Unit tests with fake local HTTP server pass
- [x] `docs/COMMERCIAL_MODEL_RUNBOOK.md` written (no fabricated numbers)

## Phase 3 – Track B1: Fail-Closed Auth
- [x] `hmac.compare_digest` in `auth.py`
- [x] `ENV=production` refuses startup if `DISABLE_AUTH=true` or weak/default `API_KEY`
- [x] `ADMIN_API_KEY` gates `/metrics`, upload, delete in production
- [x] `ALLOW_DB_UPLOAD=false` disables upload endpoint + hides UI upload zone via `/v1/config`
- [x] Auth & admin unit tests pass

## Phase 4 – Track B2/B3: PostgreSQL & MySQL HTTP API
- [x] `T2S_PROD_DB_URL` / `T2S_PROD_PG_URL` / `T2S_PROD_MYSQL_URL` registered read-only at startup
- [x] `/v1/databases` & error responses never expose credentials/DSNs
- [x] `/v1/query` routes Postgres/MySQL through `process_query_with_adapter`
- [x] `deploy/sql/readonly_role_postgres.sql` and `deploy/sql/readonly_role_mysql.sql` created
- [x] `docker-compose.test.yml` & integration tests verified (SQLite local passed; PG/MySQL skipped without Docker, wired in CI)

## Phase 5 – Track B4: Production Docker Stack
- [x] `docker-compose.prod.yml`, `deploy/Caddyfile`, hardened `Dockerfile`, `.env.prod.example`
- [x] `scripts/bootstrap.sh` & `scripts/bootstrap.ps1` generate strong random keys without overwriting `.env`
- [x] Rotating structured JSON + SQLite audit logger with key/DSN redaction
- [x] Graceful `SIGTERM` draining generation semaphore
- [x] `Makefile` targets (`prod-up`, `prod-down`, `prod-logs`, `prod-test`, `doctor`) & `scripts/smoke_prod.sh` (validated offline/YAML; live Docker execution requires Docker daemon in CI)

## Phase 6 – CI/CD & Quality Gates
- [x] `.github/workflows/ci.yml` updated (coverage gate, format/lint/secret scan, frontend build/audit, prod compose config, Docker smoke + Trivy, PG/MySQL integration, `pip-audit`)
- [x] `.pre-commit-config.yaml` includes ruff + `scan_secrets.py`

## Phase 7 – Documentation
- [x] `README.md` top section rewritten (scope, licensing notice, 3-command production quickstart, Postgres/MySQL scope update)
- [x] `docs/PRODUCTION.md`, `docs/DB_ROLES.md`, updated `docs/LOCAL_INSTALL.md`

## Phase 8 – Final Verification & Report
- [x] Final `pytest -q` (149 passed, 2 skipped), `check_phase2.py`, `ruff check .`, `ruff format --check`, `scan_secrets.py`, `eval_redteam.py`, and frontend `npm run build` passed
- [x] Live Docker Compose (`make prod-up`, `smoke_prod.sh`, `docker-compose.test.yml`) documented as `NOT RUN – requires Docker` on Windows host (docker CLI unavailable; validated in CI)
- [x] `PRODUCTION_READINESS_REPORT.md` written and committed on `prod-readiness`
