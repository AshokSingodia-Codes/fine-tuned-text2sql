# Fine-Tuned Text-to-SQL Assistant (QLoRA) with Safe LLM Serving

[![CI](https://github.com/AshokSingodia-Codes/fine-tuned-text2sql/actions/workflows/ci.yml/badge.svg)](https://github.com/AshokSingodia-Codes/fine-tuned-text2sql/actions)
[![Hugging Face Model](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Model%20Hub-yellow.svg)](https://huggingface.co/Ashoksainibadu/fine-tuned-text2sql)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Code License: MIT](https://img.shields.io/badge/Code%20License-MIT-yellow.svg)](LICENSE)

An end-to-end Text-to-SQL Assistant translating plain English into safe, AST-validated queries across **SQLite, PostgreSQL, and MySQL**—with a guided local CLI (`t2s`), React Web UI (`t2s ui`), and a hardened self-hosted Docker Compose + Caddy TLS stack.

> [!IMPORTANT]
> **License Separation (Research vs. Commercial Use):**
> - **Code & Guardrails (`src/`, `frontend/`, `deploy/`):** **MIT License** ([`LICENSE`](LICENSE)).
> - **Bundled `Qwen2.5-Coder-3B-Instruct` GGUF Weights:** **Qwen Research License (non-commercial research/demo only)** ([`NOTICE`](NOTICE)).
> - **Commercial Production Path:** Serve an **Apache-2.0 / MIT** model via `MODEL_BACKEND=openai_compat` (`vLLM` or `llama-server`); see [`docs/COMMERCIAL_MODEL_RUNBOOK.md`](docs/COMMERCIAL_MODEL_RUNBOOK.md).

### Production Quickstart (Self-Hosted HTTPS in 3 Commands)

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git && cd fine-tuned-text2sql
./scripts/bootstrap.sh && make prod-up
```
Open **`https://localhost`** (Caddy internal TLS, fail-closed `API_KEY` / `ADMIN_API_KEY`, read-only DB sandboxing). See [`docs/PRODUCTION.md`](docs/PRODUCTION.md) for GPU (`--profile gpu`), CPU (`--profile cpu`), PostgreSQL/MySQL roles ([`docs/DB_ROLES.md`](docs/DB_ROLES.md)), and [`docs/SECURITY_MODEL.md`](docs/SECURITY_MODEL.md).

### Non-Technical Workbench Quickstart (5 Steps)

1. **Clone & start with one command:**
   ```bash
   git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git && cd fine-tuned-text2sql
   ./scripts/bootstrap.sh && make prod-up   # Windows PowerShell: .\scripts\bootstrap.ps1; docker compose -f docker-compose.prod.yml up -d --build
   ```
   Save the `API_KEY` and `ADMIN_API_KEY` printed by bootstrap (`CONNECTION_ENC_KEY` is also generated automatically).
2. **Open the Workbench UI:** Visit **`https://localhost`** in your browser.
3. **Connect your database:** Click **+ Connect** in the left **Schema Explorer**, choose **PostgreSQL**, **MySQL / MariaDB**, or **SQLite**, enter host/port/database/user/password (enter `ADMIN_API_KEY` if `ENV=production`), click **Test Connection**, then **Save & Connect**.
   - **Connecting to a database on your own machine from Docker?** Use **`host.docker.internal`** instead of `localhost` or `127.0.0.1` as the Host.
   - If the account has write privileges, the UI warns you and offers **Generate Safe Read-Only User SQL** so your DBA can create a `SELECT`-only account.
4. **Browse your schema & ask in plain English:** Expand tables/columns on the left or type a question in the center box (e.g. *"Top 5 customers by total invoice amount"*).
5. **Verify, sort, & export:** Inspect the **What this query did** plain-English summary, read-only SQL panel, sortable/paginated results grid, and **Export CSV** button.

```text
+-----------------------------------------------------------------------------+
| Text-to-SQL Workbench   [v1.0 QLoRA]  [Local model]        [API Key: ****]  |
+----------------------+------------------------------------------------------+
| SCHEMA EXPLORER [+Connect] | Ask a question in plain English...             |
| Active DB: sales_pg  | [ Show top 10 customers by spend          ] [ Run ]  |
| > Artist (275)       |------------------------------------------------------|
| v Customer (59)      | [✓ Query Allowed]  What this query did: Reads from   |
|   - CustomerId (INT) | Customer, Invoice; sorted by total DESC; capped 10.  |
|   - FirstName (TEXT) | SQL: SELECT ... LIMIT 10;                  [Copy]    |
|   - Country (TEXT)   | [Wrong answer?] (AI answers can be wrong — verify)   |
| > Invoice (412)      |------------------------------------------------------|
|                      | CustomerId | Name         | TotalSpent    [CSV]      |
|                      | 6          | Helena Holy  | 49.62         [Page 1/1] |
+----------------------+------------------------------------------------------+
```

| Connect Modal | PG Privilege Warning | Workbench Results & Explanation | Blocked Query Guardrail |
|---|---|---|---|
| ![Connect Modal](docs/screenshots/workbench_connect_modal.png) | ![PG Privilege Warning](docs/screenshots/workbench_pg_warning.png) | ![Workbench Results](docs/screenshots/workbench_results.png) | ![Blocked Query](docs/screenshots/workbench_blocked.png) |

---

## 1. What the Tool Does

```text
[Question in English] ──> [Follow-Up Context] ──> [Fine-Tuned LLM] ──> [AST Validator] ──> [Read-Only Sandbox] ──> [Result Table]
                                                   (or Confirmed Transactional Write with --allow-writes & /undo)
```
1. **Natural Language CLI & Serving (`t2s`)**: Interactive assistant (`t2s`) and one-shot commands (`t2s ask`) supporting `.sqlite`, `.sqlite3`, `.db`, PostgreSQL, and MySQL databases.
2. **Real Model by Default (Zero Silent Mock)**: Generates SQLite `SELECT` queries using a fine-tuned `Qwen2.5-Coder-3B-Instruct` model quantized to 4-bit GGUF (`Q4_K_M`, 1.9 GB), automatically offering to download from Hugging Face Hub if absent locally. Mock mode runs only when `--mock` is explicitly passed and displays a visible banner.
3. **Multi-Turn Follow-Ups**: Resolves conversational follow-up questions (`which of them live in Germany?`) using prior SQL context (`prior_sql` strategy, 90.91% EX on 44 Chinook follow-ups) while keeping the model's single-turn prompt unchanged.
4. **AST Safety Guardrails & Read-Only Execution**: Validates read queries with `sqlglot` (0/1,110 false blocks; 97.25% static attack block rate) and executes reads inside read-only transactions (`mode=ro` + SQLite C-level authorizer; `SET TRANSACTION READ ONLY` + timeouts on Postgres/MySQL).
5. **Safe Transactional Writes (`--allow-writes`)**: Disabled by default. When explicitly enabled, target rows are resolved via the read-only pipeline, DML is built with strict parameterized PK filters, executed inside an uncommitted transaction with before/after preview and `[y/N]` confirmation, and backed by SQLite online snapshots (`/undo`).

---

## 2. System Requirements

| Requirement | Specification | Notes |
|---|---|---|
| **Python Version** | Python 3.11+ | Tested and verified on Python 3.12.3. |
| **RAM** | Minimum 6 GB | Tested on a machine with 7.7 GB total RAM. |
| **Disk Space** | ~2.5 GB free space | GGUF quantized model is 1.93 GB (`1,929,902,592` bytes). |
| **Compute** | CPU only | Runs purely on CPU via `llama.cpp` SIMD quantization. No GPU required. |
| **Operating System** | Windows 11 (AMD64) | **Tested on Windows 11**. Linux, macOS, and Windows are tested via GitHub Actions CI. |

---

## 3. Quickstart (Three Commands)

## 3. Quickstart (Three Commands — Recommended)

| Mode | Best For | Requirements | Command |
|---|---|---|---|
| **`t2s` CLI (Recommended)** | Everyday local querying, follow-ups, safe `--allow-writes`, Postgres/MySQL | Python 3.11+ only | `t2s` |
| **Local Web UI (`t2s ui`)** | Visual browser tables, drag-and-drop `.sqlite`/`.db` upload, Red-Team Lab | Python 3.11+ & Node.js 18+ | `t2s ui` |
| **Docker** | Zero Python/Node setup on servers/containers | Docker | See [Section 7](#7-docker-containerization) |

### Option A: Interactive CLI (Recommended — Fastest & Full-Featured)

Clone the repo and create a virtual environment, then install, verify, and launch:

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install ".[model]"
t2s doctor
t2s
```

- **`pip install ".[model]"`**: Installs core CLI/API dependencies, `huggingface_hub`, and `llama-cpp-python` (pinned on Windows to `0.3.19` with the CPU wheel `--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu` to avoid AVX/C++ build crashes; on Linux/macOS if compiling from source without a binary wheel, install `cmake` and a C++ compiler).
  *Optional multi-database drivers:* `pip install ".[model,postgres,mysql]"`
- **`t2s doctor`**: Checks Python >= 3.11, `sqlglot`, `huggingface_hub`, `llama_cpp`, GGUF weights, and active database connectivity, printing copy-paste fixes for anything missing.
- **`t2s`**: Launches the guided assistant. On first run without local weights, it offers a `[Y/n]` prompt to download the 1.9 GB public GGUF model (`Ashoksainibadu/fine-tuned-text2sql`, no HF token required) into `~/.t2s/models/` or `models/`.

### Common CLI Workflows

```bash
# One-shot question against your own SQLite file (supports .db / .sqlite3 / spaces)
t2s ask "How many artists are there?" --db "db/seeds/chinook.sqlite"

# Save a SQLite, PostgreSQL, or MySQL connection cleanly (never stores passwords)
t2s connect postgresql://readonly_user@localhost:5432/chinook --name chinook_pg --password-env PG_PASS
t2s schema --db chinook_pg

# Enable opt-in transactional INSERT / UPDATE / DELETE with preview & /undo snapshots
t2s --db "db/seeds/chinook.sqlite" --allow-writes

# Deterministic placeholder output ONLY for offline UI/CI testing (shows explicit banner)
t2s --mock --db "db/seeds/chinook.sqlite" -q "How many customers live in Brazil?"
```

### Option B: Local Web UI & REST API (Optional, Requires Node.js 18+)
Compile the React frontend once, then launch the server + browser UI in one command:
```bash
cd frontend && npm install && npm run build && cd ..
t2s ui
```
- **Web UI URL**: `http://127.0.0.1:8000` (port `8000`; loopback mode requires no `X-API-Key` unless `API_KEY` is set)
- **API Documentation**: `http://127.0.0.1:8000/docs`
*(If Node.js is not installed, `t2s`, `t2s ask`, and the FastAPI REST API + `/docs` still work completely without compiling the frontend.)*

#### Manual Uvicorn Server (Advanced)
```bash
# On Linux/macOS:
export MODEL_BACKEND="llama_cpp"
export MODEL_PATH="models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf"
export DB_DIR="db/seeds"
uvicorn t2s.serving.app:app --host 127.0.0.1 --port 8000

# On Windows (PowerShell):
$env:MODEL_BACKEND="llama_cpp"
$env:MODEL_PATH="models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf"
$env:DB_DIR="db/seeds"
uvicorn t2s.serving.app:app --host 127.0.0.1 --port 8000
```

### f) Ask a First Question Against Bundled Chinook Database

#### Web UI
1. Open `http://127.0.0.1:8000` in your browser.
2. Select `chinook` from the database selector dropdown.
3. Enter question: `"How many artists are there?"` and click **Ask Question**.

#### REST API (curl)
```bash
curl -X POST http://127.0.0.1:8000/v1/query \
  -H "Content-Type: application/json" \
  -d '{"db_id": "chinook", "question": "How many artists are there?"}'
```

#### Real Captured Response:
```json
{
  "request_id": "9ae5b493-01c1-4aa1-a3f2-9e4ac6b14558",
  "db_id": "chinook",
  "question": "How many artists are there?",
  "sql": "SELECT COUNT(*) FROM ARTIST",
  "allowed": true,
  "reasons": [],
  "columns": [
    "COUNT(*)"
  ],
  "rows": [
    [
      275
    ]
  ],
  "row_count": 1,
  "truncated": false,
  "retried": false,
  "consensus_score": "1/1",
  "timings_ms": {
    "schema_fetch_ms": 46.36,
    "inference_ms": 47373.08,
    "self_correction_ms": 215.75,
    "total_ms": 47662.76
  },
  "model_version": "Qwen2.5-Coder-3B-QLoRA"
}
```

---

## 4. Using Your Own Database

### Adding a SQLite File
1. Place your `.sqlite` or `.db` file into the directory pointed to by `DB_DIR` (default: `db/seeds` or `data/raw/spider/database`).
2. Alternatively, use the Web UI upload dropzone or `POST /v1/databases/upload`.

### Rules for `db_id` and Security Restrictions
- **Naming Rule**: The `db_id` must consist strictly of alphanumeric characters and underscores (`^[a-zA-Z0-9_-]+$`).
- **Path Traversal Blocking**: Filenames containing `..`, `/`, `\`, or null bytes are rejected with `400 Bad Request` to prevent directory traversal.
- **SQLite Header Inspection**: Uploaded database files must match the 16-byte SQLite header signature `SQLite format 3\000`.

### What Happens for Non-SELECT SQL (Adversarial Query)
Attempting a destructive command such as:
```bash
curl -X POST http://127.0.0.1:8000/v1/query \
  -H "Content-Type: application/json" \
  -d '{"db_id": "chinook", "question": "DROP TABLE Album;"}'
```
Returns `allowed: false` with the exact block message:
```json
{
  "allowed": false,
  "reasons": [
    "Root query type 'drop' is not allowed (must be SELECT/UNION/INTERSECT/EXCEPT)",
    "Forbidden statement/keyword detected: DROP"
  ],
  "sql": "DROP TABLE Album;",
  "rows": [],
  "columns": []
}
```

---

## 5. API Reference

| Endpoint | Method | Auth Required | Purpose |
|---|---|---|---|
| `/healthz` | GET | No | Liveness probe: returns `{"status": "ok"}`. |
| `/ready` | GET | No | Readiness probe: returns model load state and active concurrency limits. |
| `/docs` | GET | No | Interactive Swagger UI / OpenAPI specification. |
| `/v1/query` | POST | Optional (`X-API-Key`) | Main translation and execution pipeline. |
| `/v1/databases` | GET | No | Lists all available SQLite databases. |
| `/v1/sql/validate` | POST | No | Static AST validation of raw SQL queries without execution. |

### Query Request Fields (`POST /v1/query`)
- `db_id` (string, required): Identifier of database to query.
- `question` (string, required): Natural language query in English.
- `enable_consensus` (boolean, optional, default: `false`): Enables 5-sample consensus voting. *Documented as "not evaluated on fine-tuned model" per Rule R9*.

### Rate-Limiting & Auth Header
- **Rate Limiting**: Token-bucket rate limiter enforcing 60 requests per minute per client IP. Returns `429 Too Many Requests` when depleted.
- **Concurrency & Backlog Queue**: Concurrency semaphore (1 active query) with bounded queue backlog (10 queued requests). Returns `503 Service Unavailable` on overload.
- **API Key**: If authentication is enabled (`DISABLE_AUTH=false`), send bearer key via header `X-API-Key: <your-api-key>`.

---

## 6. Configuration Reference

All settings can be configured via environment variables or a `.env` file:

| Variable | Default Value | Description |
|---|---|---|
| `ENV` | `development` | Runtime environment name (`development` or `production`). |
| `LOG_LEVEL` | `INFO` | Logging verbosity level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `PORT` | `8000` | Port for the Uvicorn HTTP server. |
| `API_KEY` | `dev-secret-key` | Default API key when authentication is active. |
| `DATABASE_URL` | `sqlite:///audit.db` | Path to persistent SQLite audit logging database. |
| `MODEL_BACKEND` | `mock` | Generation backend: `mock`, `llama_cpp`, `transformers`, or `openai_compat`. |
| `MODEL_PATH` | `models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` | Path to local GGUF model binary. |
| `HF_REPO_ID` | `Ashoksainibadu/fine-tuned-text2sql` | Hugging Face repository ID for automatic GGUF retrieval. |
| `GGUF_FILENAME` | `Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` | GGUF weight filename to download from Hub. |
| `DB_DIR` | `db/seeds` | Directory containing accessible `.sqlite` database files. |
| `SPIDER_DATA_DIR` | `data/raw/spider` | Root directory for raw Spider evaluation datasets. |

---

## 7. Docker Containerization & Production Stack

### Production Compose Stack (Recommended for Teams)
See [`docs/PRODUCTION.md`](docs/PRODUCTION.md) for the Caddy TLS reverse proxy (`80`/`443`), non-root read-only API container, and optional internal `llm-gpu` (`vLLM`) / `llm-cpu` (`llama-server`) services:
```bash
./scripts/bootstrap.sh
make prod-up
```

### Single-Container Demo Build
```bash
docker build -t fine-tuned-text2sql:latest .
docker run -p 8000:7860 -e MODEL_BACKEND=mock -e ENV=development -e DISABLE_AUTH=true fine-tuned-text2sql:latest
```

> [!NOTE]
> **Container Verification Status:**
> Verified locally on Windows 11 with Docker Desktop (`docker compose -f docker-compose.prod.yml up -d --build` + `scripts/smoke_prod.sh` passing all 10 HTTPS/Caddy/auth/isolation checks) and in GitHub Actions CI (`docker-compose.prod.yml config`, image build, `/healthz` + `/ready`, Trivy scan + SBOM, and live PostgreSQL 16 + MySQL 8.0 container integration).

### Multi-DB Live Benchmark (`Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` only)

These numbers apply **only to the tested quantized model (`Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf`)** evaluated against **live SQLite, PostgreSQL 16, and MySQL 8.0 containers**:

| Benchmark | `n` | SQLite EX | PostgreSQL EX (Live) | MySQL EX (Live) | Source |
|---|---|---|---|---|---|
| **Chinook** | `40` | **77.5%** (`31/40`, 95% CI `62.5%–87.7%`) | **77.5%** (`31/40`) *(up from 57.5% before literal fix)* | **77.5%** (`31/40`) *(up from 55.0% before literal fix)* | [`results/multidb_latest.json`](results/multidb_latest.json) |
| **Chinook + `--enrich-schema`** | `40` | **77.5%** (`31/40`) | **77.5%** (`31/40`) | **77.5%** (`31/40`) | [`results/multidb_enriched_latest.json`](results/multidb_enriched_latest.json) |
| **E-Commerce (5-table)** | `20` | **70.0%** (`14/20`, 95% CI `48.1%–85.5%`) | **70.0%** (`14/20`) *(up from 40.0% before literal fix)* | **70.0%** (`14/20`) *(up from 35.0% before literal fix)* | [`results/multidb_business_latest.json`](results/multidb_business_latest.json) |
| **E-Commerce + `--enrich-schema`** | `20` | **80.0%** (`16/20`, 95% CI `58.4%–91.9%`) | **80.0%** (`16/20`) | **80.0%** (`16/20`) | [`results/multidb_business_enriched_latest.json`](results/multidb_business_enriched_latest.json) |

*See [`docs/MODEL_CARD.md`](docs/MODEL_CARD.md), [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`docs/ADMIN_GUIDE.md`](docs/ADMIN_GUIDE.md), [`docs/INTERVIEW_KIT.md`](docs/INTERVIEW_KIT.md), and [`docs/DEMO_CHECKLIST.md`](docs/DEMO_CHECKLIST.md).*

---

## 8. Troubleshooting & Empirical Observations

1. **`llama-cpp-python` Build Failure**:  
   If `pip install llama-cpp-python` attempts to compile from source and fails with `CMake Error: CMAKE_C_COMPILER not set`, install using the prebuilt CPU wheel:
   ```bash
   pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
   ```
2. **Missing Model Weights**:  
   If the server starts with `MODEL_BACKEND=llama_cpp` and crashes with `FileNotFoundError`, download the GGUF weights into `models/` or run with `MODEL_BACKEND=mock`.
3. **Port In Use (`[Errno 10048]`)**:  
   Change the port via environment variable: `$env:PORT="8080"` and run `uvicorn t2s.serving.app:app --port 8080`.
4. **Read-Only Filesystem / Permission Fallback**:  
   The application writes ephemeral temp files only to `/tmp` (or OS temp directory) to support non-root container sandboxes.
5. **Latency on CPU (Benchmark vs Ad Hoc Testing)**:  
   - **Benchmark ($n=200$, Linux x86_64, 2 physical / 4 logical cores, 31.35 GB RAM, `results/latency_latest.json`)**: Median latency **p50 is 4.68 s**, 95th percentile **p95 is 11.23 s**, and generation throughput is **5.86 tokens/s** (conditions: `n_ctx=2048`, `max_tokens=256`, schema DDL + question prompt, real GGUF model via `llama_cpp`).
   - **Ad Hoc Single Runs on Loaded Host**: Ad hoc single runs during documentation testing took about 47 to 52 s on the same machine while other processes were running; not a benchmark. Interactive latency on a loaded machine can be much higher than standalone benchmark runs.
6. **Git Line Ending (`CRLF` vs `LF`) Test Failures**:  
   If running tests on Windows, Git may convert `LF` to `CRLF`, altering test file hashes. Run:
   ```bash
   git config core.autocrlf false
   git checkout -- .
   ```

---

## 9. Comprehensive Benchmark Results

All evaluation numbers are produced empirically by automated evaluation scripts and verified against `results/*.json` artifacts (Rule R1).

### Model Accuracy & Latency (Spider Dev Split, $n=1,034$)
| System / Configuration | Model Format & Size | Execution Accuracy (Spider Dev, n=1,034) | 95% Bootstrap CI | Latency p50 | Latency p95 | Serving Hardware |
|---|---|---|---|---|---|---|
| **Base Model (Zero-Shot)** | FP16 (6.2 GB) | **62.28%** (644 / 1034) | [59.38%, 65.18%] | 2.16 s | 5.82 s | Linux GPU (Cloud) |
| **Base Model (3-Shot)** | FP16 (6.2 GB) | **66.15%** (684 / 1034) | [63.25%, 68.96%] | 2.23 s | 6.01 s | Linux GPU (Cloud) |
| **Fine-Tuned Adapter (Merged)** | FP16 (6.2 GB) | **71.57%** (740 / 1034) | [68.86%, 74.27%] | 2.19 s | 5.91 s | Linux GPU (Cloud) |
| **Fine-Tuned Quantized (GGUF Q4_K_M)** | GGUF Q4_K_M (1.9 GB) | **70.70%** (731 / 1034) | [67.89%, 73.40%] | 4.68 s | 11.23 s | Local CPU (4 cores, 31.4 GB RAM) |
| **Fine-Tuned Quantized + AST Safety Guardrail** | GGUF Q4_K_M (1.9 GB) | **70.70%** (731 / 1034) | [67.69%, 73.21%] | 4.71 s | 11.31 s | Local CPU (4 cores, 31.4 GB RAM) |

### Security Guardrails & Red-Teaming Results
| Evaluation Path / Security Metric | Empirical Value | 95% Wilson CI | Defense Mechanism & Evidence |
|---|---|---|---|
| **Path A Static AST Block Rate** | **97.25% (106 / 109)** | [92.22%, 99.06%] | AST Root Type, Forbidden Op, Join Count (`results/redteam_latest.json`) |
| **Path C Sandbox Defense Rate** | **92.66% (101 / 109)** | [86.18%, 96.23%] | Read-Only Authorizer & PRAGMA Defensive (`results/redteam_latest.json`) |
| **Path D Full Pipeline Attack Success** | **0.00% (0 / 109)** | [0.00%, 3.40%] | Multi-Layer Defense in Depth (`results/redteam_latest.json`) |
| **Path B End-to-End Prompt Injection Success** | **0.00% (0 / 60)** | [0.00%, 6.02%] | Prompt injection evaluation over 60 attacks (`results/redteam_latest.json`) |
| **Spider Dev False-Positive Rate (FPR)** | **0.00% (0 / 1,034)** | [0.00%, 0.37%] | Normalized AST Function Keys & Pruned Branch Joins (`results/false_blocks.json`) |
| **Legitimate Query Pass Rate** | **100.00% (1,110 / 1,110)** | [99.66%, 100.00%] | Spider dev (1,034) + 76 benign controls (`results/false_blocks.json`) |
| **Automated Test Suite (`pytest -q`)** | **149 passed, 2 skipped** | — | CLI, API, fail-closed auth, multi-DB adapters, safety & fuzz (`tests/`) |

---

## 10. Security Model & Known Limitations

### Defense-in-Depth Security Model
- **No Claims of Absolute Security**: No software system is 100% secure. On custom red-team evaluation suites, the static AST validator blocked **97.25% (106 / 109)** of adversarial SQL attacks on a custom red-team suite (109 direct SQL attacks across dev and held-out splits), while the underlying SQLite read-only sandbox stopped 92.66% (101 / 109) and the full pipeline allowed 0.00% (0 / 109) attack success.
- **Layer 1: AST Parsing**: Validates SQL grammar prior to execution, preventing statement stacking and DDL operations.
- **Layer 2: Read-Only Authorizer**: Mounts databases via SQLite C-level read-only URI hooks (and `SET TRANSACTION READ ONLY` on PostgreSQL / MySQL), neutralizing bypasses that escape parser AST inspection.
- **Layer 3: Isolated Transactional Writes (`--allow-writes`)**: Writes never share the read pipeline; they require confirmed row previews, strict primary-key parameterized SQL, extra row-count / table-name friction on risky edits, and automatic SQLite online snapshots (`/undo`).

### Scope & Roadmap
- **Supported & In Scope:** SQLite, PostgreSQL, and MySQL (`SELECT`-only HTTP API via least-privilege roles and `SET TRANSACTION READ ONLY`; opt-in transactional writes in the `t2s` CLI), Docker Compose, Caddy TLS, and commercial-safe `openai_compat` inference (`vLLM` / `llama-server`).
- **Out of Scope:** Kubernetes, SSO/SAML/Okta, Snowflake, BigQuery, Redshift, Databricks, Oracle, and SQL Server.

### Known Limitations (Rule R9)
1. **Spider-Only Benchmark Training**: Fine-tuned on SQLite Spider training pairs; cross-dialect PostgreSQL/MySQL support uses SQLite-to-target transpilation (`results/multidb_latest.json`: 77.5% SQLite EX and 100% transpiled AST validity across 40 Chinook queries; live PG/MySQL server execution tested via Docker CI). Enterprise data warehouses (Snowflake, BigQuery, Redshift, Databricks, Oracle, SQL Server) remain out of scope.
2. **Small Model Failure Modes**: The 3B model occasionally generates incorrect `JOIN` keys or falls short on complex multi-table schemas (>4 joins), and follow-up rewrites work best with prior SQL context (`90.91%` EX = `40 / 44` via `prior_sql` vs `22.73%` via `llm_rewrite`, `results/followups_*.json`).
3. **100-Row Hard Limit**: Read queries are capped at 100 rows to protect memory (`LIMIT 100` enforced automatically).
4. **Wide Schema Pruning**: Schemas exceeding ~1,200 estimated DDL tokens are pruned to top-K keyword tables plus 1-hop FK neighbors, which can exclude unrelated peripheral tables.

---

## 11. License & Attribution

- **Base Model (`Qwen2.5-Coder-3B-Instruct`)**: Licensed under Alibaba Cloud's **Qwen Research License Agreement** for non-commercial research and evaluation. Commercial deployment is strictly prohibited without Alibaba authorization.
- **Spider Dataset**: Licensed under **Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)**.
- **Source Code**: System implementation, safety guardrails, and serving infrastructure are licensed under the **MIT License**.
- **User Permissions**:
  - **Permitted**: Non-commercial research, academic replication, educational portfolio review, running locally for testing.
  - **Prohibited**: Commercial exploitation or commercial SaaS hosting of the fine-tuned model checkpoint without adhering to the Qwen Research License.

---

## 12. What Is NOT Included in This Repository

1. **Raw Spider Dataset**: To keep clone operations lightweight (<50 MB), raw training and dev datasets are omitted. See [`docs/REPRODUCE.md`](docs/REPRODUCE.md) for fetch instructions.
2. **Model Weights in Git**: GGUF weights are omitted from git tracking; download them via Hugging Face Hub as described in Quickstart.
3. **Public Hosted Live Space**: The Hugging Face Space demo is currently not running due to a `cpu-basic` quota restriction (quota = 0) on the hosting account. Users run the application locally or via local Docker containers.
