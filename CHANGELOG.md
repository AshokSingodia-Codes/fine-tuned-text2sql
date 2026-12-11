# Changelog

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
