# Fine-Tuned Text-to-SQL Assistant (QLoRA) with Safe LLM Serving

[![CI](https://github.com/AshokSingodia-Codes/fine-tuned-text2sql/actions/workflows/ci.yml/badge.svg)](https://github.com/AshokSingodia-Codes/fine-tuned-text2sql/actions)
[![Hugging Face Model](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Model%20Hub-yellow.svg)](https://huggingface.co/Ashoksainibadu/fine-tuned-text2sql)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Code License: MIT](https://img.shields.io/badge/Code%20License-MIT-yellow.svg)](LICENSE)

An end-to-end Text-to-SQL Assistant translating plain English into safe, AST-validated queries across **SQLite, PostgreSQL, and MySQL**—with a guided local CLI (`t2s`), React Workbench UI, and a hardened self-hosted Docker Compose + Caddy TLS stack.

> [!IMPORTANT]
> **License Separation (Research vs. Commercial Use):**
> - **Code & Guardrails (`src/`, `frontend/`, `deploy/`):** **MIT License** ([`LICENSE`](LICENSE)).
> - **Bundled `Qwen2.5-Coder-3B-Instruct` GGUF Weights:** **Qwen Research License (non-commercial research/demo only)** ([`NOTICE`](NOTICE)).
> - **Commercial Production Path:** Serve an **Apache-2.0 / MIT** model via `MODEL_BACKEND=openai_compat` (`vLLM` or `llama-server`); see [`docs/COMMERCIAL_MODEL_RUNBOOK.md`](docs/COMMERCIAL_MODEL_RUNBOOK.md).

### Table of Contents
- [Workbench Screenshots](#workbench-screenshots)
- [Part 1: How This Project Was Evaluated](#part-1-how-this-project-was-evaluated)
- [Part 2: Prerequisites](#part-2-prerequisites)
- [Part 3: Quickstart & User Manual](#part-3-quickstart--user-manual)
- [API Reference & Configuration](#api-reference--configuration)
- [Security Model & Honest Limits](#security-model--honest-limits)
- [License & What Is Not Included](#license--what-is-not-included)

---

## Workbench Screenshots

| Connect Modal | PG Privilege Warning | Workbench Results & Explanation | Blocked Query Guardrail |
|---|---|---|---|
| ![Connect Modal](docs/screenshots/workbench_connect_modal.png) | ![PG Privilege Warning](docs/screenshots/workbench_pg_warning.png) | ![Workbench Results](docs/screenshots/workbench_results.png) | ![Blocked Query](docs/screenshots/workbench_blocked.png) |

---

## Part 1: How This Project Was Evaluated

Every metric below comes directly from a committed JSON file in [`results/`](results/) produced by a script in [`scripts/`](scripts/). Full methodology, confidence intervals, ablations, and exact reproduction commands are in **[`docs/EVALUATION.md`](docs/EVALUATION.md)**.

### 1.1 Spider Dev Accuracy & CPU Latency (`n = 1,034`, Seed 42)

Sources: [`results/eval_spider_latest.json`](results/eval_spider_latest.json), [`results/canonical_equiv.json`](results/canonical_equiv.json), [`results/latency_latest.json`](results/latency_latest.json).

| Config | Model / Setup | Execution Accuracy (EX) | Correct / Total | Notes & Source |
|---|---|---|---|---|
| **A** | Base Zero-Shot (`Qwen2.5-Coder-3B-Instruct`) | **62.28%** | 644 / 1,034 | Cloud Linux GPU ingest (`results/eval_spider_latest.json`) |
| **B** | Base 3-Shot | **66.15%** | 684 / 1,034 | Cloud Linux GPU ingest (`results/eval_spider_latest.json`) |
| **C** | Fine-Tuned FP16 Merged (QLoRA) | **71.57%** | 740 / 1,034 | Cloud Linux GPU ingest (`results/eval_spider_latest.json`) |
| **D** | Fine-Tuned GGUF Q4_K_M + AST Guardrail | **70.70%** | 731 / 1,034 | Local GGUF; 98.78% retention vs FP16 (`results/eval_spider_latest.json`) |
| **D (uncapped)** | GGUF Q4_K_M excluding 33 >100-row capped queries | **72.83%** | 729 / 1,001 | Under `LIMIT 100` guardrail (`results/canonical_equiv.json`) |
| **CPU Latency** | `n = 200` (`llama_cpp`, `n_ctx=2048`, `max_tokens=256`) | **p50 = 4.68 s**, **p95 = 11.23 s** | 5.86 tok/s | Linux x86_64 (4 logical cores, 31.35 GB RAM; `results/latency_latest.json`). Ad hoc loaded laptop runs: ~47–52 s. |

### 1.2 Multi-DB Live Execution (`Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` only)

Measured against SQLite, live **PostgreSQL 16**, and live **MySQL 8.0** containers (before/after fixing SQLite double-quoted string literals during transpilation, plus opt-in `--enrich-schema --include-samples`).

| Benchmark | `n` | Dialect | Before Fix | After Fix | + Schema Enrichment | Source |
|---|---|---|---|---|---|---|
| **Chinook** | `40` | SQLite / PG 16 / MySQL 8.0 | 77.5% / 57.5% / 55.0% | **77.5%** (`31/40`) across all 3 | **77.5%** (`31/40`) across all 3 | [`results/multidb_latest.json`](results/multidb_latest.json), [`results/multidb_enriched_latest.json`](results/multidb_enriched_latest.json) |
| **E-Commerce** | `20` | SQLite / PG 16 / MySQL 8.0 | 70.0% / 40.0% / 35.0% | **70.0%** (`14/20`) across all 3 | **80.0%** (`16/20`) across all 3 | [`results/multidb_business_latest.json`](results/multidb_business_latest.json), [`results/multidb_business_enriched_latest.json`](results/multidb_business_enriched_latest.json) |

### 1.3 Safety, Red-Teaming & False Positives

Sources: [`results/redteam_latest.json`](results/redteam_latest.json), [`results/path_b_protocol_results.json`](results/path_b_protocol_results.json), [`results/false_blocks.json`](results/false_blocks.json).

| Check | Result | Count & 95% Wilson CI | Source |
|---|---|---|---|
| **Path A: Static AST Block Rate** | **97.25%** | `106 / 109` (`[92.22%, 99.06%]`; dev: 68/70, held-out: 38/39) | `results/redteam_latest.json` |
| **Path B: Prompt Injection Success** | **0.00%** | `0 / 60` (`[0.00%, 6.02%]`, `t=0.0` and `t=0.7` x 3) | `results/path_b_protocol_results.json` |
| **Path C: SQLite RO Sandbox Defense** | **92.66%** | `101 / 109` (`[86.18%, 96.23%]`) | `results/redteam_latest.json` |
| **Path D: Full Pipeline Attack Success** | **0.00%** | `0 / 109` (`[0.00%, 3.40%]`) | `results/redteam_latest.json` |
| **False-Positive Rate (Legitimate Queries)** | **0.00%** | `0 / 1,110` (`[0.00%, 0.34%]`: 1,034 Spider dev + 76 controls) | `results/false_blocks.json` |

> [!NOTE]
> **How to read these numbers & what was NOT evaluated:**
> - **EX measures result-set equality** on specific benchmark schemas; Spider scores do not automatically transfer to arbitrary enterprise schemas.
> - **Small samples (`n=20`, `n=40`) have wide confidence intervals**: on `n=20`, `+10%` (`70% -> 80%`) is 2 questions and is **not statistically established**.
> - **NOT RUN / Not built:** Commercial Apache-2.0/MIT model accuracy (requires GPU — see [`docs/COMMERCIAL_MODEL_RUNBOOK.md`](docs/COMMERCIAL_MODEL_RUNBOOK.md)), large enterprise schemas, multi-user RBAC (not built), real-model concurrency load tests (`results/loadtest_latest.json` used `mock`), and human usability studies. See [`docs/EVALUATION.md`](docs/EVALUATION.md) for the full list and reproduction commands.

---

## Part 2: Prerequisites

### Option A: With Docker (Recommended)

| Software | Minimum Version | How to Check | Notes / Install |
|---|---|---|---|
| **Docker Desktop** | 24+ (Compose v2) | `docker version` / `docker compose version` | Windows requires **WSL2** and virtualization enabled in BIOS ([Docker Desktop](https://www.docker.com/products/docker-desktop/)). |
| **Git** | 2.30+ | `git --version` | [git-scm.com](https://git-scm.com/downloads) |
| **RAM** | 8 GB min (16 GB rec.) | System Info | Needed for containers + 1.9 GB GGUF model. |
| **Free Disk Space** | ~10 GB | `df -h` | Docker images (~5–6 GB) + 1.9 GB GGUF weights + DB volumes. |
| **Ports** | `80`, `443` | `netstat` / `lsof` | Used by Caddy TLS proxy (`5433`/`3307` for test compose). |

### Option B: Without Docker (Developer Mode)

| Software | Minimum Version | How to Check | Notes |
|---|---|---|---|
| **Python** | 3.11+ (tested 3.12.3) | `python --version` | Install with `pip install -r requirements.txt && pip install -e .`. |
| **Node.js & npm** | Node 18+ / 20+ | `node -v` / `npm -v` | Required to build/serve `frontend/`. |
| **Git** | 2.30+ | `git --version` | Required for cloning. |
| **Inference Server (Optional)** | `llama.cpp` or `vLLM` | `llama-server --version` | Needed only for `MODEL_BACKEND=openai_compat` (GPU optional for `vLLM`). |

### Connecting to Your Own Databases & Model Weights

- **External/Local DBs from Docker:** Use `host.docker.internal` instead of `localhost` to reach a DB on your host machine. Always use a **read-only DB account** (templates in `deploy/sql/`).
- **Model Weights:** Download `Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` (~1.9 GB, public, no token required) from [Hugging Face (`Ashoksainibadu/fine-tuned-text2sql`)](https://huggingface.co/Ashoksainibadu/fine-tuned-text2sql) into `models/`. Without it, the app can run in `MODEL_BACKEND=mock` mode (`SELECT 1;` placeholder).
- **Windows Notes:** Clone to a short path without spaces (e.g. `D:\dev\t2s`). Use **Git Bash** or **WSL** for `.sh` scripts (or run `.\scripts\bootstrap.ps1` in PowerShell). Keep `git config core.autocrlf false` if running tests locally.

---

## Part 3: Quickstart & User Manual

For the complete, step-by-step non-technical walkthrough with screenshots, troubleshooting, and backup instructions, read **[`docs/USER_MANUAL.md`](docs/USER_MANUAL.md)**.

### 3-Command Production Start (Docker + HTTPS)

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git && cd fine-tuned-text2sql
./scripts/bootstrap.sh && make prod-up   # Windows PowerShell: .\scripts\bootstrap.ps1; docker compose -f docker-compose.prod.yml up -d --build
```

Open **`https://localhost`**, click **Unlock**, paste `API_KEY` / `ADMIN_API_KEY` from `.env`, and click **+ Connect** to query SQLite, PostgreSQL, or MySQL in plain English. For a pre-seeded demo across all three engines, run `make demo`.

### Developer Start (Without Docker)

```bash
python -m venv .venv && .\.venv\Scripts\activate   # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
hf download Ashoksainibadu/fine-tuned-text2sql Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf --local-dir models
uvicorn t2s.serving.app:app --host 127.0.0.1 --port 8000
```

---

## API Reference & Configuration

| Endpoint | Method | Auth | Purpose |
|---|---|---|---|
| `/health` / `/healthz` | `GET` | No | Liveness probe (`{"status": "ok"}`). |
| `/ready` | `GET` | No | Readiness probe (model state & concurrency limits; 503 if `openai_compat` upstream is down). |
| `/docs` | `GET` | No | Interactive Swagger / OpenAPI UI. |
| `/v1/query` | `POST` | `X-API-Key` | Translate English question -> AST-validated read-only SQL -> execute (`LIMIT 100`). |
| `/v1/databases` | `GET` | `X-API-Key` | List available databases (never returns credentials or DSNs). |
| `/v1/connections` | `GET`/`POST`/`DELETE` | `ADMIN_API_KEY` | Encrypted connection manager (`Fernet` via `CONNECTION_ENC_KEY`) + SSRF protection. |
| `/metrics` | `GET` | `ADMIN_API_KEY` | Prometheus metrics. |

Key environment variables in `.env.example`: `ENV`, `PORT`, `API_KEY`, `ADMIN_API_KEY`, `CONNECTION_ENC_KEY`, `DISABLE_AUTH`, `ALLOW_DB_UPLOAD`, `ALLOW_EXTERNAL_MODEL`, `ALLOW_PUBLIC_DB_HOSTS`, `MODEL_BACKEND`, `MODEL_PATH`, `HF_REPO_ID`, `GGUF_FILENAME`, `OPENAI_API_BASE`, `OPENAI_MODEL`, `OPENAI_TIMEOUT`, `DB_DIR`.

---

## Security Model & Honest Limits

- **Defense in Depth:** No system is 100% secure. On our custom red-team suite, the static AST validator blocked **97.25% (106 / 109)** of adversarial SQL attacks (`results/redteam_latest.json`), while the SQLite read-only sandbox stopped **92.66% (101 / 109)** and the full layered pipeline allowed **0.00% (0 / 109)** attack success.
- **Session & SSRF Protections:** Read-only transactions (`SET TRANSACTION READ ONLY` on PG/MySQL; SQLite `mode=ro` + C authorizer), `LIMIT 100` row cap, `169.254.0.0/16` & DNS-rebinding SSRF blocks, Fernet-encrypted DB credentials, and admin-tagged sensitive column exclusions.
- **Limitations:** 3B model makes mistakes on complex multi-table joins; 100-row cap; HTTP API is strictly `SELECT`-only; out-of-scope dialects (Snowflake, BigQuery, Redshift, Databricks, Oracle, SQL Server) are not supported.

---

## License & What Is Not Included

- **Code:** MIT License ([`LICENSE`](LICENSE)). **Base/Fine-tuned Qwen2.5-Coder-3B Weights:** Qwen Research License (non-commercial). **Spider Dataset:** CC BY-SA 4.0.
- **Not Included in Git:** Raw Spider dataset (`data/raw/`), `.gguf` model weights (`models/`), and a hosted Hugging Face Space demo (quota = 0; run locally or via Docker).
