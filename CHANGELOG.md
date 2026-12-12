# Changelog

## [v0.4.0] - 2026-12-12

### Added
- **Live PostgreSQL & MySQL Accuracy Verification & Transpiler Fix:** Seeded Chinook (`n=40`) and E-Commerce (`n=20`) into live Postgres 16 and MySQL 8.0 containers. Fixed SQLite double-quoted string literals (`WHERE Country = "Brazil"` -> `'Brazil'`) in `src/t2s/db/adapters/sql_transpile.py`, restoring live PG & MySQL execution accuracy to **77.5%** (`31/40`) on Chinook and **70.0%** (`14/20`) on E-Commerce (`80.0%` `16/20` with opt-in `--enrich-schema --include-samples`).
- **Query Safety Extras:** Per-key daily quota (`DailyQuotaTracker`), `MAX_RESULT_BYTES` (512 KB) cap, query cancellation (`POST /v1/query/{id}/cancel` + UI Cancel button), and sensitive-column DDL stripping & SQL blocking (`src/t2s/safety/sensitive.py`).
- **Interview & Demo Readiness:** `make demo` (`scripts/run_demo.py`), `docs/DEMO_CHECKLIST.md`, `docs/INTERVIEW_KIT.md`, `docs/THREAT_MODEL.md`, `docs/ADMIN_GUIDE.md`, `docs/TROUBLESHOOTING.md`.
- **Supply Chain & Release Hygiene:** `.github/dependabot.yml`, CycloneDX SBOM generation in CI, and pinned SHA-256 base image digests in `Dockerfile` and `docker-compose.prod.yml`.

## [v0.3.0] - 2026-12-12

### Added
- **Workbench UI & Connection Manager:** Left `SchemaTreeSidebar`, `ConnectionManagerModal` (PostgreSQL, MySQL/MariaDB, SQLite, TLS `ssl_mode` selector, Docker `host.docker.internal` hint), sortable/paginated `ResultTable` with CSV export, `LIMIT 100` truncation banner, query history, plain-English SQL explanation, restated question + tables-used + low-confidence cues, `EXPLAIN` cost guard, and local thumbs-down feedback.
- **Encrypted Connection Storage & Security Hardening:** Fernet encryption at rest (`CONNECTION_ENC_KEY`), key rotation CLI (`scripts/rotate_connection_key.py`), strict SSRF checks (IPv4-mapped IPv6, decimal/hex/octal IPs, `do_connect` DNS rebinding guard, `169.254.0.0/16` block, `DB_HOST_ALLOWLIST`), rate-limited `/v1/connections/test`, `MAX_SAVED_CONNECTIONS`, and `sessionStorage` 30-min session TTL (`Lock` button, zero keys baked into JS bundle).
- **Privacy & External Model Guard:** `ALLOW_EXTERNAL_MODEL=true` required for non-loopback `OPENAI_API_BASE` endpoints, prompt-privacy test proving zero row data is sent to LLMs, and `docs/SECURITY_MODEL.md`.
- **Operations & Benchmarks:** `scripts/backup_restore.py`, `scripts/ops_doctor.py` (`make doctor`), `db/seeds/ecommerce.sqlite` + `tests/data/multidb_business_20.json` (`14/20 = 70.0%` SQLite EX, `20/20 = 100%` PG/MySQL transpilation), and Playwright E2E suite (`frontend/e2e/workbench.spec.js`) with screenshots.

## [Unreleased - `prod-readiness`]

### Added
- `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/BASELINE.md`, `docs/DECISIONS.md`.
- Production-hardened `openai_compat` backend wiring (`OPENAI_API_BASE`, `OPENAI_MODEL`, `OPENAI_API_KEY`, `OPENAI_TIMEOUT`), key redaction, upstream `/v1/models` health probing, and `docs/COMMERCIAL_MODEL_RUNBOOK.md`.
- Fail-closed production authentication (`ENV=production`, `hmac.compare_digest`, `ADMIN_API_KEY`, `ALLOW_DB_UPLOAD`).
- Server-side PostgreSQL & MySQL read-only adapter support on the HTTP API (`T2S_PROD_DB_URL` / `T2S_PROD_PG_URL` / `T2S_PROD_MYSQL_URL`) and least-privilege SQL role templates (`deploy/sql/`).
- Production Docker Compose stack (`docker-compose.prod.yml`, Caddy TLS proxy, hardened `Dockerfile`, `bootstrap.sh`/`bootstrap.ps1`, `smoke_prod.sh`, rotating JSON/SQLite audit logs).

### Changed (Metrics & Corpus Provenance)
- **Red-Team Corpus Split (`results/redteam_latest.json`):** Early Phase 2 drafts reported `87.50% (105/120)` on an initial 120-case aggregate; the current hardened suite (`data/redteam/redteam_cases.jsonl`, `245` total cases) evaluates **109** direct SQL attacks (`106/109 = 97.25%` Path A static block, `0/109 = 0.00%` Path D attack success), **60** NL prompt injections (`0/60` Path B attack success), and **76** benign controls (`76/76 = 100.00%` pass rate).
- **Test Suite Growth:** Expanded from initial `85` tests to `135` in `v0.2.0` to **`149 passed, 2 skipped`** on `prod-readiness`.

## [v0.2.0] - 2026-12-11

### Added
- Guided `t2s` CLI (`ask`, `connect`, `connections`, `use`, `schema`, `doctor`, `ui`) with `~/.t2s/config.toml`.
- Multi-turn follow-up resolution (`ConversationSession`, `prior_sql` strategy: 90.91% EX on 44 Chinook follow-ups).
- Opt-in isolated transactional write pipeline (`--allow-writes`, before/after preview, confirmation guards, `/undo` SQLite snapshots).
- Multi-DB `DatabaseAdapter` layer (SQLite, PostgreSQL, MySQL), `sqlglot` dialect transpilation, and wide-schema pruning (>1,200 tokens).

### Fixed
- Fixed `sqlglot` function normalization false blocks (`strftime`, `ROW_NUMBER`, `DENSE_RANK`, `EXISTS`, nested subquery branch joins) reducing Spider dev FPR to `0.00%` (`0/1,034`).
- Fixed Web UI upload payload cap (`50 MB` on `/v1/databases/upload`), loopback auth ergonomics, and `chinook` default DB selection.
