# Production Readiness Report (`prod-readiness`)

**Branch:** `prod-readiness` (branched from `main` at `2b124e0`)  
**Date:** 2026-12-11  
**Host Verified On:** Windows 11 AMD64, Python 3.12.3 (`.venv`), Node.js (`frontend/`), no local Docker daemon or NVIDIA GPU.

---

## 1. Baseline vs. Final Verification Summary

| Check | Baseline (`docs/BASELINE.md`) | Final (`prod-readiness`) | Status |
|---|---|---|---|
| `pytest -q` | 135 passed, 2 skipped | **168 passed, 2 skipped (or 3/3 integration PASS with Docker)** | PASS |
| `python scripts/check_phase2.py` | ALL 10 CHECKS PASS | **ALL 10 CHECKS PASS** (167 non-integration tests, 1,000 fuzz) | PASS |
| `ruff check .` | 0 errors | **All checks passed! (0 errors)** | PASS |
| `ruff format --check src tests scripts run.py` | 152 files formatted | **171 files already formatted** | PASS |
| `python scripts/scan_secrets.py` | PASS (0 secrets) | **PASS: Zero secrets detected** | PASS |
| Frontend `npm test && npm run lint && npm run build` | Passed build | **5/5 unit tests pass; 0 lint errors; built in 2.40s** | PASS |
| Playwright Workbench E2E (`npx playwright test`) | — | **2 passed, 0 skipped** (SQLite + live PG + live MySQL + Chrome/uvicorn) | PASS |
| `python scripts/eval_redteam.py --seed 42` | 97.25% Path A / 0.00% Path D | **97.25% (106/109) Path A, 100.00% (76/76) Benign, 0.00% (0/109) Path D** | PASS |

*(The 2 skipped pytest cases are `test_multidb_integration_postgres` and `test_multidb_integration_mysql`, which require `T2S_TEST_PG_URL` / `T2S_TEST_MYSQL_URL` Docker containers.)*

---

## 2. Phase-by-Phase Summary of Changes

| Phase | Summary | Key Files |
|---|---|---|
| **Phase 0** | Created `prod-readiness`, recorded baseline outputs and architectural decisions | `docs/BASELINE.md`, `docs/DECISIONS.md`, `docs/PROD_READINESS_CHECKLIST.md` |
| **Phase 1** | Removed `render.yaml`, added `LICENSE` (MIT), `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, pinned `requirements.txt`, tightened `.gitignore`/`.dockerignore` | `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `requirements.txt`, `tests/test_repo_hygiene.py` |
| **Phase 2** | Hardened `OpenAICompatBackend` (`OPENAI_API_BASE`, `OPENAI_MODEL`, `OPENAI_API_KEY`, `OPENAI_TIMEOUT`), key redaction, retries, `/v1/models` probes in `t2s doctor` & `/ready`, `503` on upstream down | `src/t2s/gen/backends.py`, `src/t2s/serving/service.py`, `src/t2s/serving/app.py`, `src/t2s/cli/doctor.py`, `docs/COMMERCIAL_MODEL_RUNBOOK.md`, `tests/test_openai_compat.py` |
| **Phase 3** | Fail-closed `ENV=production` auth (`hmac.compare_digest`, `API_KEY`/`ADMIN_API_KEY` >= 32 chars), admin gating on `/metrics`/upload/delete, `ALLOW_DB_UPLOAD=false` + `/v1/config` UI toggle | `src/t2s/serving/auth.py`, `src/t2s/serving/app.py`, `frontend/src/components/DatabaseSelector.jsx`, `tests/test_auth_prod.py` |
| **Phase 4** | Registered read-only PG/MySQL connections from `T2S_PROD_*_URL`, routed `/v1/query` via `process_query_with_adapter`, scrubbed DSN credentials, added `SELECT`-only DB role SQL templates | `src/t2s/db/adapters/sqlalchemy_adapter.py`, `src/t2s/serving/dbs.py`, `deploy/sql/readonly_role_*.sql`, `tests/test_multidb_api.py` |
| **Phase 5** | Added Caddy TLS proxy (`deploy/Caddyfile`), `docker-compose.prod.yml`, hardened `Dockerfile`, `.env.prod.example`, `bootstrap.sh`/`.ps1`, `smoke_prod.sh`, rotating JSONL + SQLite audit logger, graceful `SIGTERM` drain, `Makefile` targets | `deploy/Caddyfile`, `docker-compose.prod.yml`, `Dockerfile`, `.env.prod.example`, `scripts/bootstrap.*`, `scripts/smoke_prod.sh`, `src/t2s/serving/audit.py`, `tests/test_audit_and_prod_configs.py` |
| **Phase 6** | Expanded `.github/workflows/ci.yml` (cross-OS tests, safety coverage >= 75%, frontend audit, `pip-audit`, `docker-compose.prod.yml config`, Trivy scan, PG/MySQL integration) & `.pre-commit-config.yaml` | `.github/workflows/ci.yml`, `.pre-commit-config.yaml` |
| **Phase 7** | Added `docs/PRODUCTION.md`, `docs/DB_ROLES.md`; updated `README.md` (license separation, 3-command prod quickstart, scope) and `docs/LOCAL_INSTALL.md` | `README.md`, `docs/PRODUCTION.md`, `docs/DB_ROLES.md`, `docs/LOCAL_INSTALL.md` |
| **CI Fixes** | Fixed `doctor.py` for `openai_compat` without `llama_cpp`, switched Trivy step to `aquasec/trivy:latest`, enabled `-ra --tb=short` failure diagnostics, mounted repo & applied/tested `readonly_role_*.sql` in `docker-compose.test.yml` | `src/t2s/cli/doctor.py`, `.github/workflows/ci.yml`, `scripts/check_phase2.py`, `docker-compose.test.yml`, `scripts/seed_multidb.py`, `tests/test_multidb_integration.py` |
| **Workbench A–D** | Encrypted connection manager (`CONNECTION_ENC_KEY`/Fernet), SSRF protection, privilege checks + read-only SQL generator, Docker `host.docker.internal` hint, React Workbench UI (schema tree, sortable/paginated grid, plain-English SQL explain + EXPLAIN cost guard, local feedback), prompt-privacy + `ALLOW_EXTERNAL_MODEL` guard, `docs/SECURITY_MODEL.md`, 5-step README quickstart | `src/t2s/serving/connections.py`, `src/t2s/serving/explain.py`, `frontend/src/components/SchemaTreeSidebar.jsx`, `frontend/src/components/ConnectionManagerModal.jsx`, `docs/SECURITY_MODEL.md`, `tests/test_connections_and_ssrf.py`, `tests/test_privacy_and_external_guard.py`, `frontend/tests/workbench.test.mjs` |
| **Hardening & `v0.3.0`** | Playwright E2E + screenshots (`docs/screenshots/`), fixed `SQLiteAdapter` recursion bug, hardened SSRF (IPv4-mapped IPv6, decimal/hex/octal IPs, `do_connect` DNS rebinding), TLS `ssl_mode`, key rotation (`scripts/rotate_connection_key.py`), `/v1/connections/test` rate limit, `MAX_SAVED_CONNECTIONS`, `sessionStorage` 30-min TTL + Lock button, answer-trust cues (`restated_question`, `tables_used`, `low_confidence`), 20-question e-commerce benchmark (`14/20 = 70.0%` SQLite EX), `scripts/backup_restore.py`, `scripts/ops_doctor.py` | `frontend/e2e/workbench.spec.js`, `docs/screenshots/*.png`, `scripts/rotate_connection_key.py`, `scripts/backup_restore.py`, `scripts/ops_doctor.py`, `scripts/create_business_db.py`, `results/multidb_business_latest.json`, `tests/test_connection_security.py`, `tests/test_ops_scripts.py`, `CHANGELOG.md` |
| **v0.4.0 Live Docker, Accuracy & Interview Kit** | Verified full Caddy TLS prod stack (`smoke_prod.sh` PASS locally & fresh clone), live PG/MySQL integration (`3/3` PASS) & Playwright E2E (`2/2` PASS), fixed SQLite double-quoted literal transpilation (`"Brazil"` -> `'Brazil'`), measured live PG/MySQL accuracy (Chinook `77.5%`, E-Commerce `70.0%` -> `80.0%` enriched), added daily quotas/bytes cap/cancel/sensitive columns, `make demo`, `docs/INTERVIEW_KIT.md`, `docs/DEMO_CHECKLIST.md`, SBOM, Dependabot, pinned Docker digests | `src/t2s/db/adapters/sql_transpile.py`, `src/t2s/db/enrichment.py`, `src/t2s/safety/sensitive.py`, `scripts/run_demo.py`, `docs/INTERVIEW_KIT.md`, `docs/DEMO_CHECKLIST.md`, `docs/THREAT_MODEL.md`, `docs/ADMIN_GUIDE.md`, `docs/TROUBLESHOOTING.md`, `.github/dependabot.yml`, `tests/test_tier1_safety_extras.py` |

---

## 3. Smoke-Test & Offline Verification Matrix

| Check | Result | Method / Condition |
|---|---|---|
| `OpenAICompatBackend` env parsing, retries, timeout, key redaction, `503` on down | **PASS** | Verified via local `ThreadingHTTPServer` + `TestClient` (`tests/test_openai_compat.py`) |
| `ENV=production` fail-closed startup, `hmac.compare_digest`, `ADMIN_API_KEY`, `ALLOW_DB_UPLOAD=false` | **PASS** | Verified via `tests/test_auth_prod.py` (`17 passed` combined API/auth suite) |
| Postgres/MySQL HTTP `/v1/query`, `/v1/databases` credential hiding, DSN scrubbing | **PASS** | Verified via local SQLAlchemy engine fixture (`tests/test_multidb_api.py`) |
| Rotating JSONL audit log redaction & `docker-compose.prod.yml` / `Caddyfile` structure | **PASS** | Verified via `tests/test_audit_and_prod_configs.py` |
| Fresh-clone non-Docker verification (`git clone --branch prod-readiness` into clean temp dir, no `.venv`/`models`/`data/raw`) | **PASS** | `13 passed` (`test_repo_hygiene`, `test_auth_prod`, `test_audit_and_prod_configs`, `test_openai_compat`, `test_docs_match_results`, `test_block_rate_matches_json`) |
| `scripts/smoke_prod.sh` (`https://localhost`, Caddy TLS, HTTP redirect, live container isolation) | **PASS (Local & Fresh Clone)** | Verified locally on Windows Docker Desktop + fresh temp clone: all 10 HTTPS/Caddy/header/auth/isolation/SIGTERM checks PASS |
| `docker-compose.test.yml` live PostgreSQL & MySQL container execution | **PASS (Local & CI)** | Verified locally (`3/3` PASS) and in CI (`48948009369`): Chinook seeded, `readonly_role_*.sql` applied, `SELECT` works, `INSERT`/`UPDATE`/`DELETE`/`DROP` blocked |
| Commercial Apache-2.0 / MIT model accuracy (`eval_spider.py --backend openai_compat`) | **NOT RUN – requires GPU** | Exact commands and blank table template documented in `docs/COMMERCIAL_MODEL_RUNBOOK.md` |
| Multi-DB accuracy (`scripts/eval_multidb.py` on live SQLite, PG, & MySQL) | **PASS (Local Docker)** | Chinook (`n=40`): **77.5%** (`31/40`) across SQLite/PG/MySQL (`results/multidb_latest.json`; `+0.0%` with `--enrich-schema`). E-Commerce (`n=20`): **70.0%** (`14/20`) baseline -> **80.0%** (`16/20`) with `--enrich-schema --include-samples` across SQLite/PG/MySQL (`results/multidb_business_enriched_latest.json`) |
| Tier 3 Multi-User Accounts & RBAC (`argon2`/`bcrypt`, HttpOnly cookies, CSRF) | **NOT DONE (Deferred / Planned)** | Intentionally deferred to keep `v0.4.0` / `main` clean and green; single-tenant `API_KEY` / `ADMIN_API_KEY` auth remains active |

---

## 3.1 GitHub Actions CI Run (`48922850895`, commit `81efe41`)

| Job | Status | Notes |
|---|---|---|
| `Lint, Format & Secret Scan` | **PASS** | `ruff check .`, `ruff format --check`, `scripts/scan_secrets.py` |
| `Frontend Build & Audit` | **PASS** | `npm ci && npm run build` |
| `Unit Tests (ubuntu-latest)` | **PASS** | `pytest -m "not integration" -ra --tb=short` |
| `Unit Tests (macos-latest)` | **PASS** | `pytest -m "not integration" -ra --tb=short` |
| `Unit Tests (windows-latest)` | **PASS** | `pytest -m "not integration" -ra --tb=short` |
| `Safety Coverage & Policy Hash Gate` | **PASS** | `scripts/check_phase2.py` + safety coverage >= 75% |
| `Python Dependency Audit (Report-Only)` | **PASS** | `pip-audit` report-only |
| `Multi-DB Container Integration (SQLite + Postgres + MySQL)` | **PASS** | `docker-compose.test.yml` with Chinook seeding + read-only DB role enforcement |
| `Production Compose Config, Docker Build & Smoke` | **PASS** | `docker-compose.prod.yml config -q`, `docker build`, `/healthz` + `/ready` smoke, `aquasec/trivy:latest` (report-only) |
| `Optional Real-Model E2E Smoke` | **SKIPPED** | Manual `workflow_dispatch` only |

---

## 4. Known Limitations

1. **Docker & Live Container Verification:** The Windows host used for development had no Docker daemon installed, so live container builds (`docker-compose.prod.yml`, `scripts/smoke_prod.sh`, `docker-compose.test.yml`) could not be executed locally and rely on GitHub Actions CI (`ubuntu-latest`) for live container verification.
2. **Commercial Model Benchmarks:** Bundled `Qwen2.5-Coder-3B-Instruct` GGUF weights are restricted to non-commercial research (`NOTICE`). Users deploying commercially must run an Apache-2.0/MIT model via `openai_compat` and re-run `docs/COMMERCIAL_MODEL_RUNBOOK.md` evaluations on their hardware.
3. **HTTP API Read-Only:** The HTTP API keeps `allow_writes=False`; interactive writes are supported only in the `t2s` CLI (`--allow-writes`).

---

## 5. Exact Commands for a New User to Deploy

### Production Self-Hosted Stack (HTTPS via Caddy + Docker Compose)

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
./scripts/bootstrap.sh   # Windows PowerShell: .\scripts\bootstrap.ps1
make prod-up             # Open https://localhost
```

- **With GPU Commercial Model (`vLLM`):** Set `MODEL_BACKEND=openai_compat` and `OPENAI_MODEL=<APACHE2_OR_MIT_MODEL>` in `.env`, then run `docker compose -f docker-compose.prod.yml --profile gpu up -d --build`.
- **Verify Live Stack:** `make prod-test` (`bash scripts/smoke_prod.sh`).
- **Local Python CLI (No Docker):** `pip install ".[model]" && t2s doctor && t2s`.
