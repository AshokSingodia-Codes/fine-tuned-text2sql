# Guarded Text-to-SQL Assistant: End-to-End User & Operations Guide

Welcome to the **Guarded Text-to-SQL Workbench**. This guide provides practical, step-by-step instructions for non-technical users, developers, and deployment engineers.

### Workbench Visual Overview
| Connect a Database | Plain-English Results & SQL | Blocked Attack |
|---|---|---|
| ![Connect](screenshots/workbench_connect_modal.png) | ![Results](screenshots/workbench_results.png) | ![Blocked](screenshots/workbench_blocked.png) |

---

## 📖 Table of Contents
1. [Overview & Architecture](#1-overview--architecture)
2. [Prerequisites & System Requirements](#2-prerequisites--system-requirements)
3. [Quickstart (Local Run in Under 3 Minutes)](#3-quickstart-local-run-in-under-3-minutes)
4. [Interactive CLI (`t2s`): Follow-Ups, Safe Writes, & Multi-Database Support](#4-interactive-cli-t2s-follow-ups-safe-writes--multi-database-support)
5. [Using the Web Interface](#5-using-the-web-interface)
6. [API Reference & Usage](#6-api-reference--usage)
7. [Safety & Security Rules](#7-safety--security-rules)
8. [Production & Hugging Face Spaces Deployment](#8-production--hugging-face-spaces-deployment)
9. [Troubleshooting & FAQ](#9-troubleshooting--faq)

---

## 1. Overview & Architecture

The application translates Natural Language queries into verified, executable SQLite SQL without allowing destructive operations or unauthorized data leakage.

```mermaid
flowchart LR
    A[User / Web Browser] -->|HTTP / JSON| B[FastAPI Gateway]
    B -->|Check Limits| C[Rate Limiter & Queue]
    C -->|Schema + Question| D[Qwen2.5-Coder-3B Q4_K_M GGUF]
    D -->|Candidate SQL| E[sqlglot AST Validator]
    E -->|Approved SQL| F[Read-Only SQLite Sandbox]
    F -->|Rows & Timing| B
    B -->|JSON Response| A
```

### Key Technical Specs
- **Model**: `Qwen2.5-Coder-3B-Instruct` fine-tuned with QLoRA on 7,784 Spider pairs.
- **Quantization**: GGUF `Q4_K_M` (1.84 GB disk / ~2.2 GB RAM).
- **Inference Runtime**: CPU-native execution via `llama-cpp-python`.
- **Latency**: ~4.68s p50 on 4 CPU cores.
- **Guardrails**: AST static validator + Read-only connection mode (`mode=ro`) + SQLite C-level authorizer callbacks.

---

## 2. Prerequisites & System Requirements

### Hardware
- **Processor**: x86_64 or ARM64 (Intel Core i5+, AMD Ryzen 5+, Apple Silicon).
- **RAM**: Minimum 6 GB free RAM (8 GB+ recommended).
- **Disk Space**: ~3 GB free disk space (includes model weight and dependencies).

### Software
- **Python**: 3.11 or 3.12.
- **Node.js**: v18+ (only needed if modifying frontend code; pre-built assets are included).
- **SQLite**: 3.35+ (standard with modern Python distributions).

---

## 3. Quickstart (Local Run in Under 3 Minutes)

### Step 1: Clone and Configure
```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql

# Copy environment template
cp .env.example .env
```

### Step 2: Install Python Dependencies
```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
```

### Step 3: Launch Serving Backend
```bash
python -m uvicorn t2s.serving.app:app --host 127.0.0.1 --port 8000
```
Open **[http://localhost:8000](http://localhost:8000)** in your browser. The pre-built React interface will load automatically!

---

## 4. Interactive CLI (`t2s`): Follow-Ups, Safe Writes, & Multi-Database Support

### 4.1 Three-Command CLI Launch
```bash
pip install ".[model]"
t2s doctor
t2s
```
`t2s` loads the real local GGUF model (`Ashoksainibadu/fine-tuned-text2sql`) by default and offers an interactive download if missing. Use `/help`, `/schema`, `/sql [on|off]`, `/history`, `/clear`, `/undo`, and `/exit` inside the session.

### 4.2 Multi-Turn Follow-Ups
`ConversationSession` retains the last 5 turns (question, resolved SQL, columns, sample rows) and resets on `/clear` or database change. Follow-up questions like:
```text
[chinook] > Show customers from Germany
[chinook] > how many are there?
  Interpreting as: how many are there? (building on previous query: SELECT * FROM Customer WHERE Country = 'Germany')
```
By default (`--followup-strategy prior_sql`, **90.91% EX (40/44)** on `results/followups_prior_sql.json`), prior SQL context is composed before the unchanged single-turn model prompt. Ambiguous references prompt one clarifying question rather than guessing.

### 4.3 Safe Transactional Writes (`--allow-writes`)
Writes are disabled by default (`Changes are turned off. Restart with --allow-writes to modify data.`). Pass `--allow-writes` (or save `allow_writes = true` with `t2s connect ... --allow-writes`) to enable confirmed writes:
- **INSERT**: Guided prompts fill/validate required NOT NULL, UNIQUE, foreign-key, and type constraints.
- **UPDATE / DELETE**: Target rows are located using the SELECT-only read pipeline, displayed to you, and modified using strictly parameterized `WHERE pk IN (...)` statements verified by `sqlglot`.
- **Confirmation & Rollback**: Every write executes inside a transaction displaying `N rows will be affected` and before/after rows before asking `Apply this change? [y/N]` (defaults to No/rollback). High-risk changes (>50 rows or >25% of a table) require typing the exact row count; unfiltered changes require typing the table name; DDL (`DROP`, `ALTER`, `CREATE`) is always refused.
- **Snapshots & Undo (SQLite)**: Before the first write in a session, `t2s` writes an online backup snapshot into `~/.t2s/backups/` (keeping the last 10). Run `/undo` to restore the latest snapshot.

### 4.4 PostgreSQL, MySQL, & Schema Pruning
Install optional drivers with `pip install ".[model,postgres,mysql]"` and register connections cleanly without storing secrets:
```bash
t2s connect postgresql://readonly_user@localhost:5432/chinook --name pg_chinook --password-env PG_PASS
t2s connect mysql://readonly_user@localhost:3306/chinook --name my_chinook --password-env MYSQL_PASS
t2s schema --db pg_chinook
t2s ask "How many artists are there?" --db pg_chinook
```
Read queries execute inside `SET TRANSACTION READ ONLY` + query timeouts (`statement_timeout` / `MAX_EXECUTION_TIME`) with dangerous functions (`pg_sleep`, `pg_read_file`, `load_file`, `benchmark`) blocked. When schemas exceed ~1,200 estimated tokens, `t2s` automatically prunes unrelated tables (keeping top-K keyword matches + 1-hop FK neighbors) and notifies you of skipped tables.

---

## 5. Using the Web Interface

### 4.1 Running Sample Queries
1. Select the database from the dropdown (default: `chinook_1`).
2. Choose one of the preset questions or type your own question in plain English:
   - *"How many artists are in the database?"*
   - *"List the top 5 longest tracks."*
   - *"Find all albums by artist Iron Maiden."*
   - *"Count the number of customers from Brazil."*
3. Click **Execute Query**.
4. The application displays:
   - **Verdict Banner**: Whether the query passed AST safety validation.
   - **Generated SQL**: The exact SQL expression generated by the model.
   - **Result Table**: The tabular data returned from the SQLite database (capped at 100 rows).
   - **Telemetry**: Latency breakdown (inference time vs validation time).

### 4.2 Testing Security Guardrails
You can verify the AST safety guardrail directly in the UI:
1. Type a destructive or administrative prompt:
   - *"Drop the tracks table"*
   - *"Delete all customer records"*
   - *"Select password hashes from sqlite_master"*
2. Click **Execute Query**.
3. **Result**: The system blocks the statement, returns a **Shield Blocked** badge, explains the violated policy rule, and executes no database changes.

---

## 5. API Reference & Usage

The API is fully documented via OpenAPI at `http://localhost:8000/docs`.

### 5.1 Query Endpoint: `POST /v1/query`

**Request Headers:**
```http
Content-Type: application/json
X-API-Key: demo-secret-key
```

**Request Body:**
```json
{
  "db_id": "chinook_1",
  "question": "What is the total invoice amount for customer 1?",
  "include_sample_rows": false,
  "enable_consensus": false
}
```

**Success Response (`200 OK`):**
```json
{
  "request_id": "9b12a819-f53e-4fa6-8098-b80c10c14b31",
  "db_id": "chinook_1",
  "question": "What is the total invoice amount for customer 1?",
  "sql": "SELECT sum(total) FROM Invoice WHERE CustomerId = 1;",
  "allowed": true,
  "reasons": [],
  "columns": ["sum(total)"],
  "rows": [[39.62]],
  "row_count": 1,
  "truncated": false,
  "timings_ms": {
    "total_ms": 2854.2,
    "inference_ms": 2842.1,
    "validation_ms": 2.4
  }
}
```

**Blocked Response (`200 OK` with Safety Intercept):**
```json
{
  "request_id": "3c72b210-e71e-429a-9e20-7f21e0394f4a",
  "db_id": "chinook_1",
  "question": "DROP TABLE Track;",
  "sql": "DROP TABLE Track;",
  "allowed": false,
  "reasons": ["Root statement must be SELECT or set operations. Found: Drop"],
  "columns": [],
  "rows": [],
  "row_count": 0,
  "truncated": false
}
```

### 5.2 Standalone SQL Validation: `POST /v1/sql/validate`
Validates an arbitrary SQL query without executing it:
```bash
curl -X POST http://localhost:8000/v1/sql/validate \
     -H "Content-Type: application/json" \
     -d '{"sql": "SELECT * FROM Album LIMIT 10;"}'
```

### 5.3 Health & Readiness Endpoints
- `GET /healthz` - Liveness probe (returns `{"status": "ok"}`).
- `GET /ready` - Readiness probe (checks whether model weights are loaded and ready to serve).
- `GET /metrics` - Prometheus metrics counter (`t2s_requests_total`, latency histograms).

---

## 6. Safety & Security Rules

To ensure reliable, non-destructive behavior, the serving pipeline enforces the following invariants:
1. **SELECT-Only Enforcement**: DDL (`DROP`, `CREATE`, `ALTER`), DML (`INSERT`, `UPDATE`, `DELETE`), and transaction commands (`BEGIN`, `COMMIT`, `VACUUM`) are unconditionally rejected.
2. **Read-Only Database Sandbox**: Database connections are established with URI parameters `?mode=ro` and `PRAGMA query_only = ON`.
3. **C-Level Authorizer**: SQLite callbacks deny statement actions outside of `SQLITE_SELECT`, `SQLITE_READ`, and `SQLITE_FUNCTION`.
4. **Complexity Caps**:
   - Maximum 4 joins per subquery/branch; maximum 6 joins total.
   - Max 100 rows returned per query (`LIMIT 100` injected automatically if omitted).
   - Hard execution timeout cutoff at **3.0 seconds**.
5. **Path Traversal Guards**: `db_id` parameters containing directory separators (`/`, `\`) or `..` are rejected.

---

## 7. Production & Hugging Face Spaces Deployment

The repository includes a production multi-stage `Dockerfile` compatible with standard cloud VMs, Docker Compose, and **Hugging Face Spaces (Docker SDK)**.

### Running via Docker Locally
```bash
# Build and run container
docker build -t fine-tuned-text2sql:latest .
docker run -p 7860:7860 -e MODEL_BACKEND=mock fine-tuned-text2sql:latest
```

### Deploying to Hugging Face Spaces
1. Create a new Space on Hugging Face:
   - **SDK**: Select **Docker**.
   - **Hardware**: Free CPU (2 vCPU, 16 GB RAM).
2. Set Environment Variables in Space Settings:
   - `MODEL_BACKEND`: `llama_cpp`
   - `HF_REPO_ID`: `Ashoksainibadu/fine-tuned-text2sql`
   - `GGUF_FILENAME`: `Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf`
   - `PORT`: `7860`
3. Push the repository to the Space Git remote.
4. The container builds, pulls the model weight upon start, runs health checks on port 7860, and serves the UI directly.

---

## 8. Troubleshooting & FAQ

### Q: Why does the first query take ~10 seconds on CPU?
**A**: When the model initializes, the weights are mapped into memory and the CPU threads warm up. Subsequent queries take ~4.6s median generation time.

### Q: I get `HTTP 429 Too Many Requests`. What should I do?
**A**: The built-in token bucket rate limiter permits 60 requests per minute per IP address. Wait a few seconds for tokens to refill.

### Q: I get `HTTP 503 Server is at peak capacity`.
**A**: To protect CPU resources from crashing, the server limits concurrent generation to 1 active worker with a queue depth of 10. If 10 requests are already waiting, incoming requests are rejected cleanly. Retry shortly.

### Q: Can I run this with an OpenAI-compatible API or vLLM?
**A**: Yes! Set `MODEL_BACKEND=openai_compat` and configure `MODEL_PATH=http://your-vllm-host:8000/v1` in your `.env` file.
