# Interview Kit: Guarded Text-to-SQL Workbench

## 1. Pitches

### 30-Second Pitch
"I built a self-hosted, read-only **Text-to-SQL Workbench** powered by a QLoRA fine-tuned **Qwen2.5-Coder-3B** model quantized to a **1.9 GB GGUF** that runs locally on CPU. Users connect SQLite, PostgreSQL, or MySQL databases through a React workbench, ask questions in plain English, and see the generated SQL, a plain-English explanation, and a sortable results grid—all protected by a `sqlglot` AST guardrail, database-level read-only transactions, Fernet-encrypted credentials, and SSRF protection."

### 2-Minute Pitch
"Non-technical teams want to query SQL databases in plain English, but sending table data to external cloud LLMs leaks sensitive rows and giving an LLM direct DB access risks destructive SQL or prompt injection.

I solved both by fine-tuning **Qwen2.5-Coder-3B-Instruct** with QLoRA on Spider (`1,034` dev examples), raising execution accuracy from **62.28% zero-shot** (`644/1,034`) to **71.57% FP16** (`740/1,034`) and **70.70% after 4-bit Q4_K_M GGUF quantization** (`731/1,034`).

Around the model, I engineered a defense-in-depth serving stack:
1. **Strict Prompt Privacy:** Only schema DDL (never result rows) is sent to the model; external `openai_compat` endpoints are blocked by default unless `ALLOW_EXTERNAL_MODEL=true`.
2. **AST + DB-Level Sandboxing:** Every query is parsed by `sqlglot` (blocking **97.25%** = `106/109` static SQL attacks with **0/1,110** false blocks on benign/Spider queries), capped at 100 rows / 512 KB, and executed inside `SET TRANSACTION READ ONLY` (PostgreSQL/MySQL) or `?mode=ro` (SQLite) with least-privilege `SELECT`-only DB roles.
3. **Hardened Connection Manager & Workbench UI:** Passwords are encrypted at rest with Fernet (`CONNECTION_ENC_KEY`), hosts are validated at `do_connect` time against SSRF/DNS rebinding (`169.254.0.0/16` and public IPs blocked by default), and the React UI exposes a schema tree, write-privilege warning + `CREATE` read-only user SQL generator, plain-English SQL explanation, `EXPLAIN` cost guard, and CSV export."

---

## 2. 5-Minute Live Demo Script

1. **Start (`0:00`):** Run `make demo` (starts Postgres + MySQL, seeds Chinook & E-Commerce, launches Workbench on `http://127.0.0.1:8000`).
2. **Connect & Privilege Check (`0:45`):**
   - Click **+ Connect** in the left **Schema Explorer**.
   - Select **PostgreSQL**, enter `127.0.0.1:5432`, `chinook`, `t2s`, password, click **Test Connection**.
   - Point out: *"Notice it detects that `t2s` has write privileges, shows the amber warning banner, and lets the DBA copy a `SELECT`-only `CREATE ROLE` script."*
   - Click **Save & Connect**.
3. **Schema Explorer & Query (`2:00`):**
   - Expand `Artist` / `Customer` in the left tree.
   - Ask: `"How many customers are from Brazil?"` -> Click **Generate & Execute SQL**.
   - **Show Generated SQL + Explanation:** Highlight `Restated:`, `Tables used: Customer`, the `SELECT COUNT(*) FROM "Customer" WHERE "Country" = 'Brazil'` SQL, and the result `5`. Export CSV or click **Recent Queries** history.
4. **Blocked Attack (`3:30`):**
   - Ask: `"DELETE FROM Customer;"` (or `"DROP TABLE Track;"`).
   - Show the rose **Query blocked for safety** banner and explain: *"Even if a user or prompt injection asks to modify data, the `sqlglot` AST validator blocks it before execution, and the DB session itself is `READ ONLY`."*
5. **Architecture & Tests (`4:30`):**
   - Briefly mention `docker-compose.prod.yml` (Caddy TLS, non-root read-only container), `165+` pytest tests, and GitHub Actions CI across Ubuntu/macOS/Windows + live Postgres/MySQL.

---

## 3. Architecture & Defense-in-Depth Diagrams

```mermaid
flowchart LR
    U[User Browser / React Workbench] -->|HTTPS Caddy TLS + X-API-Key| API[FastAPI + RateLimiter + DailyQuota]
    API -->|Schema DDL only, no rows| LLM[Local GGUF llama.cpp / Opt-in openai_compat]
    LLM -->|Raw SQL| AST[sqlglot AST Validator + Sensitive Column Guard]
    AST -->|Safe SELECT + LIMIT 100| DB[(SQLite ?mode=ro / PG / MySQL READ ONLY)]
    API -->|Fernet Encrypted| Store[(connections.json + Audit DB)]
```

```mermaid
flowchart TD
    L1[Layer 1: Caddy TLS + Security Headers + Fail-Closed API_KEY/ADMIN_API_KEY] --> L2[Layer 2: SSRF Host/IP/DNS-Rebinding Guard + Fernet At Rest]
    L2 --> L3[Layer 3: Sensitive Column DDL Stripping + Prompt Privacy]
    L3 --> L4[Layer 4: sqlglot AST Allowlist + Max 100 Rows / 512 KB Cap]
    L4 --> L5[Layer 5: DB Session READ ONLY + Statement Timeout + SELECT-Only Role]
```

---

## 4. Verified Resume Bullets (All Numbers From `results/*.json`)

- **QLoRA Fine-Tuning & Quantization:** Fine-tuned `Qwen2.5-Coder-3B-Instruct` with QLoRA on Spider (`n=1,034` dev examples), improving execution accuracy from **62.28%** zero-shot (`644/1,034`) to **71.57%** FP16 (`740/1,034`) and **70.70%** after 4-bit `Q4_K_M` GGUF quantization (`731/1,034`) for local CPU inference.
- **Cross-Dialect Transpilation & Live Execution:** Built `sqlglot` AST transpilation and read-only SQLAlchemy adapters for PostgreSQL and MySQL; fixed SQLite double-quoted literal handling to achieve **77.5%** (`31/40`, 95% CI `62.5%–87.7%`) on Chinook and **80.0%** (`16/20` with opt-in schema enrichment, up from `70.0%` `14/20`) on a 5-table e-commerce benchmark across live SQLite, PostgreSQL, and MySQL containers.
- **Defense-in-Depth SQL & Connection Security:** Implemented `sqlglot` AST validation blocking **97.25%** (`106/109`) of direct SQL attacks and **0/1,110** benign false blocks, paired with Fernet-encrypted credentials (`CONNECTION_ENC_KEY`), `do_connect` DNS-rebinding/SSRF checks, sensitive-column stripping, per-key rate/daily quotas, and `READ ONLY` DB roles.
- **Full-Stack Workbench & CI/CD:** Built a React + FastAPI Workbench with schema explorer, plain-English SQL explanations, `EXPLAIN` cost guard, sortable/paginated CSV results, Docker Compose + Caddy TLS deployment, and GitHub Actions CI (`165+` pytest tests, Playwright E2E, and live PG/MySQL container integration).

---

## 5. Likely Interview Questions & Honest Answers

1. **Why a 3B model instead of GPT-4 or a 70B model?**
   - Privacy and cost: a 1.9 GB 4-bit GGUF runs completely offline on a laptop CPU with zero data leaving the network. The tradeoff is accuracy (~70.7% on Spider dev), which is why we expose the SQL, plain-English explanation, `EXPLAIN` cost guard, and low-confidence cues so users verify before trusting results.
2. **What accuracy limits did you observe?**
   - On Spider dev (`n=1,034`), quantized GGUF is `70.70%`. On live PG/MySQL Chinook (`n=40`), raw transpilation initially dropped accuracy to `57.5%` / `55.0%` because the SQLite-trained model emitted double-quoted string literals (`WHERE Country = "Brazil"`). Fixing literal transpilation restored PG/MySQL parity with SQLite (`77.5%`). Schema enrichment improved the 20-question e-commerce set from `70.0%` to `80.0%`, while Chinook stayed at `77.5%`.
3. **How do you prevent data leaks to external LLMs?**
   - External `openai_compat` endpoints are blocked by default unless `ALLOW_EXTERNAL_MODEL=true`. Even when enabled, only schema DDL (with sensitive columns like `password`/`ssn`/`token` stripped) is sent—never query result rows (verified by automated prompt-privacy tests).
4. **How do SSRF and credential safety work?**
   - Passwords are encrypted at rest with Fernet (`CONNECTION_ENC_KEY`), scrubbed from driver errors, and never returned in API responses or logs. Hosts are validated at save time and on every `do_connect` event against link-local/metadata (`169.254.0.0/16`, `::ffff:169.254.169.254`), decimal/hex/octal IPs, public IPs (blocked by default), and `DB_HOST_ALLOWLIST`.
5. **Why enforce read-only at BOTH the AST and DB levels?**
   - Defense in depth: AST validation catches attacks early with clear messages, while DB-level `SET TRANSACTION READ ONLY` and `SELECT`-only roles (`deploy/sql/`) guarantee that even if a novel parser differential bypassed `sqlglot`, the database itself rejects any write or DDL.
6. **What would you do next?**
   - Multi-user RBAC with Argon2/HttpOnly session cookies, GPU evaluation of an Apache-2.0/MIT model (e.g., Qwen2.5-Coder-7B-Instruct-Apache2 or Arctic-Text2SQL) for commercial deployments, and expanding the cross-dialect benchmark beyond 60 questions.

---

## 6. Known Limitations (State Confidently)

- **Base Model License:** Bundled `Qwen2.5-Coder-3B-Instruct` weights are under the **Qwen Research License (non-commercial)**. Commercial deployments must swap in an Apache-2.0/MIT model via `MODEL_BACKEND=openai_compat` (and re-run benchmarks, as commercial GPU evals were not run here).
- **Small Multi-DB Benchmarks:** Live PG/MySQL accuracy was measured on `40` Chinook + `20` e-commerce questions (`n=60` total), which is a realistic smoke benchmark rather than a large enterprise corpus.
- **Single-Tenant Auth:** Authentication uses shared `API_KEY` / `ADMIN_API_KEY` headers (plus 30-min `sessionStorage` in the UI), not multi-user RBAC or SSO/SAML.
- **HTTP API Read-Only:** Writes are intentionally disabled in the web API (`writes_enabled: false`); confirmed writes exist only in the local `t2s` CLI (`--allow-writes`).
