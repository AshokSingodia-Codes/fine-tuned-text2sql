# Security Policy

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities, credential leaks, or AST/sandbox bypasses.

1. Report issues privately via GitHub Security Advisories (**Security → Advisories → New draft security advisory**) on `AshokSingodia-Codes/fine-tuned-text2sql`.
2. Include reproduction steps, affected component (`validator.py`, `executor.py`, `auth.py`, `sqlalchemy_adapter.py`, or `docker-compose.prod.yml`), and minimal proof-of-concept SQL/payloads.
3. Expect an initial triage response within 72 hours.

## Threat Model Summary

The serving and CLI layers enforce defense-in-depth across independent boundaries:

1. **HTTP Edge & Auth (`src/t2s/serving/auth.py`, Caddy proxy):**
   - Production mode (`ENV=production`) fails closed if `DISABLE_AUTH=true` or `API_KEY` is missing, weak (<32 chars), or default.
   - Constant-time key verification (`hmac.compare_digest`).
   - Separate `ADMIN_API_KEY` for `/metrics`, database uploads, and database deletion.
   - Caddy reverse proxy terminates TLS, strips server version headers, sets HSTS/CSP/`X-Frame-Options: DENY`, and enforces request size caps.
2. **AST Validation (`src/t2s/safety/validator.py`, `src/t2s/db/adapters/sql_transpile.py`):**
   - Rejects non-SELECT root statements, DDL/DML nodes, stacked statements, comments, denied tables/columns, disallowed functions, and excessive joins.
   - Enforces automatic `LIMIT 100` capping.
3. **Read-Only Database Sandbox:**
   - HTTP API enforces `allow_writes=False` strictly.
   - SQLite runs via `?mode=ro`, `PRAGMA query_only = ON`, C-level authorizer whitelist (`SQLITE_SELECT`, `SQLITE_READ`, `SQLITE_FUNCTION`), and 3.0s progress-handler timeout.
   - PostgreSQL & MySQL run inside `SET TRANSACTION READ ONLY` + query timeouts (`statement_timeout` / `MAX_EXECUTION_TIME`) and should be backed by least-privilege `SELECT`-only DB roles (`deploy/sql/`).
4. **Secret Hygiene:**
   - No secrets or DSNs with passwords in git, API responses, or logs (`scripts/scan_secrets.py`).
