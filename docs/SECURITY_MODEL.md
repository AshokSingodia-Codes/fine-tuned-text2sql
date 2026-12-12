# Security Model

This document explains what the **Text-to-SQL Workbench** protects, what it does **not** protect, and where your data goes.

---

## 1. Where Your Data Goes

| Data Type | Default Local Mode (`llama_cpp` / local `openai_compat`) | External Model Mode (`ALLOW_EXTERNAL_MODEL=true`) |
|---|---|---|
| **Database table & column names (DDL)** | Stays on your machine | Sent to `OPENAI_API_BASE` to generate SQL (UI shows amber **External model** warning) |
| **Natural-language question** | Stays on your machine | Sent to `OPENAI_API_BASE` |
| **Query result rows** | **Never sent to any model** (stays between DB and your browser) | **Never sent to any model** |
| **Database passwords** | Encrypted at rest with Fernet (`CONNECTION_ENC_KEY`) in `reports/connections.json` (`0600`) | Encrypted at rest locally; never sent to any model or returned in API responses |

> By default, external (non-loopback) `OPENAI_API_BASE` URLs are **blocked at startup**. You must explicitly set `ALLOW_EXTERNAL_MODEL=true` to use a remote model endpoint.

---

## 2. What Is Protected

1. **Read-Only SQL Guardrails (AST + DB Session):**
   - Every generated query is parsed by `sqlglot` (`SQLValidator`) and restricted to single-statement `SELECT` queries against tables/columns in the active schema.
   - `DROP`, `INSERT`, `UPDATE`, `DELETE`, `ALTER`, `ATTACH`, `PRAGMA`, stacked statements, and file/sleep functions are blocked before execution.
   - **Database-level read-only enforcement:** SQLite opens in `?mode=ro` URI mode; PostgreSQL runs with `SET TRANSACTION READ ONLY` and `statement_timeout`; MySQL/MariaDB runs with `SET SESSION TRANSACTION READ ONLY` and `MAX_EXECUTION_TIME`.
   - Results are capped at `100` rows in the API/UI.
2. **Privilege Inspection & Least-Privilege User SQL:**
   - When testing or saving a PostgreSQL/MySQL connection, the backend inspects the account's grants. If the account can write or run DDL, the Workbench shows a warning banner and generates a copy-paste `CREATE` read-only user script from `deploy/sql/`.
3. **Encrypted Credentials at Rest & Secret Redaction:**
   - Saved DB passwords are encrypted using `cryptography.fernet.Fernet` (`CONNECTION_ENC_KEY`). `GET /v1/connections` and `/v1/databases` never return passwords or DSNs.
   - Driver exceptions and logs pass through `scrub_dsn_credentials` / `scrub_secret`.
4. **SSRF & Host Allowlist Protection:**
   - Cloud metadata / link-local IPs (`169.254.0.0/16`, `fe80::/10`), multicast, and unspecified addresses are **always blocked**.
   - Public/external DB hosts are blocked by default unless `ALLOW_PUBLIC_DB_HOSTS=true`. Optional `DB_HOST_ALLOWLIST` restricts allowed hosts/CIDRs.
5. **Fail-Closed Production Auth:**
   - In `ENV=production`, startup refuses to run if `DISABLE_AUTH=true`, or if `API_KEY` / `ADMIN_API_KEY` are missing, weak, identical, or `< 32` characters. Connection management, DB uploads, and `/metrics` require `X-Admin-Key`.

---

## 3. What Is NOT Protected (Out of Scope / User Responsibility)

- **AI Accuracy:** A `SELECT` query can be syntactically valid and read-only yet still answer the wrong business question (e.g., wrong join or filter). Always review the generated SQL and plain-English explanation before acting on results.
- **Row-Level / Column-Level Access Control:** The Workbench sees whatever the connected database user can `SELECT`. If a table contains PII, use a dedicated DB role (`deploy/sql/`) that only has `SELECT` on approved tables/views.
- **Multi-Tenant Enterprise SSO:** SAML/Okta/Kubernetes RBAC are explicitly out of scope; deploy behind Caddy/TLS with `API_KEY` and `ADMIN_API_KEY` for team access.
- **CLI `--allow-writes`:** Interactive CLI writes (guarded by preview + confirmation + backups) are disabled in the HTTP API (`writes_enabled: false`).
