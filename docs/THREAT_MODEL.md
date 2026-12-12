# Threat Model

## Assets Protected
- **Database Integrity & Availability:** Customer/business tables in SQLite, PostgreSQL, and MySQL.
- **Database Credentials & API Keys:** `API_KEY`, `ADMIN_API_KEY`, `CONNECTION_ENC_KEY`, and saved DB passwords.
- **Row-Level Data Confidentiality:** Query result rows must never be sent to external LLM endpoints.

## Threat Matrix & Mitigations

| Threat | Attack Vector | Mitigation | Residual Risk |
|---|---|---|---|
| **Destructive SQL / Stacked Queries** | Prompt injection or malicious NL input causing `DROP`/`DELETE`/`INSERT` | `sqlglot` AST allowlist (`SQLValidator`), single-statement check, `SET TRANSACTION READ ONLY` + `SELECT`-only DB roles (`deploy/sql/`) | Read-only queries cannot mutate data; sensitive columns are stripped from DDL and blocked |
| **Credential Theft** | Reading `connections.json`, API responses, or driver error logs | Fernet encryption at rest (`CONNECTION_ENC_KEY`), `0600` file perms, `scrub_secret`/`scrub_dsn_credentials` | Host root/admin access to both `.env` and `connections.json` can decrypt |
| **SSRF / Cloud Metadata Access** | Entering `169.254.169.254`, `::ffff:169.254.169.254`, hex/decimal IP, or DNS rebinding | `validate_db_host` + `do_connect` hook blocks link-local/metadata, decimal/hex/octal IPs, public IPs by default, and enforces `DB_HOST_ALLOWLIST` | None for unauthenticated users (`X-Admin-Key` required in production) |
| **Data Exfiltration to Cloud LLMs** | Pointing `OPENAI_API_BASE` to an external endpoint | External endpoints blocked unless `ALLOW_EXTERNAL_MODEL=true`; only schema DDL (never rows) sent to LLM | Schema table/column names are sent to external LLM when opted in |
| **DoS / Credential Stuffing** | Flooding `/v1/query` or `/v1/connections/test` | Per-key `RateLimiter` (60/min query, 10/min test), `DailyQuotaTracker`, `MAX_RESULT_BYTES` (512 KB), `LIMIT 100`, `statement_timeout` | Tune limits per deployment capacity |
