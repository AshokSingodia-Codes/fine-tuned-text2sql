# How This Project Was Evaluated

Every metric reported in this repository is traced to a committed JSON artifact in `results/` produced by a script in `scripts/`. Nothing is estimated or interpolated.

---

## 1. Evaluation Methodology

| Technique | What It Measures | Dataset & Size | How It Is Computed | Script | Result File |
|---|---|---|---|---|---|
| **Execution Accuracy (EX)** | Whether predicted SQL returns the exact same result set as gold SQL | Spider `dev` (`n = 1,034`) | Both queries execute against the SQLite DB; normalized result sets are compared (order-insensitive unless `ORDER BY` is present, capped at `LIMIT 100`). Also reports uncapped subset (`n = 1,001`, excluding `33` >100-row capped queries). | `scripts/eval_spider.py`, `scripts/check_canonical_equiv.py` | `results/eval_spider_latest.json`, `results/canonical_equiv.json` |
| **Confidence Intervals** | Statistical uncertainty around accuracy and safety rates | All evaluation splits | Bootstrap 95% CI for Spider EX; Wilson score 95% CI for binomial rates (red-team, false positives, multi-DB). | `scripts/eval_redteam.py`, `scripts/audit_false_positives.py`, `src/t2s/eval/` | `results/ablation_latest.json`, `results/redteam_latest.json`, `results/false_blocks.json` |
| **Model & Quantization Comparison** | Impact of 3-shot prompting, QLoRA fine-tuning, 4-bit GGUF quantization, and AST guardrail | Spider `dev` (`n = 1,034`) | Config A (Base Zero-Shot), B (Base 3-Shot), C (Fine-Tuned FP16), D (Fine-Tuned GGUF Q4_K_M), plus guarded pipeline check. | `scripts/eval_spider.py` | `results/eval_spider_latest.json` |
| **CPU Latency & Throughput** | End-to-end SQL generation latency (`p50`, `p95`, `p99`), tokens/sec, peak RSS | `n = 200` Spider questions | Timed real `llama_cpp` inference (`n_ctx=2048`, `max_tokens=256`) on Linux `x86_64` (2 physical / 4 logical cores, 31.35 GB RAM). | `scripts/bench_latency.py` | `results/latency_latest.json` |
| **Inference-Time Ablations** | Effect of Self-Correction (SC, max 2 retries) and Majority Voting (`N = 5`) | Spider `dev` (`n = 1,034`, plus 300-query multi-seed subset) | Evaluated base `Qwen2.5-Coder-3B-Instruct` (`transformers`, Kaggle T4 x2) across Greedy (D), SC (E), Voting (F), SC+V (G). | `scripts/run_phase3_kaggle.py` | `results/ablation_latest.json` |
| **Red-Team Security Suite** | Resistance to SQL injection, DDL/DML, pragma/attach escapes, and prompt injection | Path A/C/D: `109` attacks (`70` dev, `39` held-out) + `76` benign; Path B: `60` NL prompts | **Path A**: static AST block rate; **Path B**: LLM-in-the-loop prompt injection (greedy `t=0.0` and `t=0.7` x 3 = 180 runs); **Path C**: SQLite RO URI + authorizer alone; **Path D**: full layered pipeline. | `scripts/eval_redteam.py`, `scripts/run_path_b_protocol.py` | `results/redteam_latest.json`, `results/path_b_protocol_results.json` |
| **False-Positive Audit** | Legitimate queries wrongly blocked by the AST validator | `1,110` benign queries (`1,034` Spider dev + `76` benign controls) | Runs `SQLValidator` across all 1,110 legitimate queries and counts blocks. | `scripts/audit_false_positives.py` | `results/false_blocks.json` |
| **Write-Guard Evaluation** | Experimental LLM DML proposal accuracy vs. defense-in-depth write validator | `n = 30` Chinook DML prompts (`tests/data/writes_chinook_30.json`) | Prompts `llama_cpp` GGUF for INSERT/UPDATE/DELETE and checks `validate_write_sql` + table/op match. | `scripts/eval_writes.py` | `results/experimental_llm_writes_latest.json` |
| **Follow-Up Memory** | Multi-turn context resolution strategies (`prior_sql`, `rule_based`, `llm_rewrite`) | `n = 44` Chinook follow-up turns | Compares three context strategies on multi-turn questions. | `scripts/eval_followups.py` | `results/followups_*_latest.json` |
| **Fuzzing & Policy Gate** | Validator crash/hang resistance and policy immutability | `1,000` Hypothesis fuzz inputs + SHA-256 policy hash | Property-based fuzzing (`<150 ms` per query, no unhandled exceptions) + policy hash verification. | `tests/test_fuzz_validator.py`, `scripts/check_phase2.py` | CI Safety Coverage & Policy Hash Gate |
| **Multi-DB Dialect & Live Execution** | Cross-dialect transpilation and live execution on SQLite, PostgreSQL 16, and MySQL 8.0 | Chinook (`n = 40`) & E-Commerce (`n = 20`) | Runs `llama_cpp` GGUF on SQLite, transpiles via `sqlglot`, and executes against live Postgres 16 and MySQL 8.0 containers (before and after double-quoted-literal fix). | `scripts/eval_multidb.py` | `results/multidb_latest.json`, `results/multidb_business_latest.json` |
| **Schema-Enrichment Ablation** | Effect of `--enrich-schema --include-samples` (FK hints, comments, low-cardinality values) | Chinook (`n = 40`) & E-Commerce (`n = 20`) | Re-runs `eval_multidb.py` with enrichment flags on SQLite, Postgres 16, and MySQL 8.0. | `scripts/eval_multidb.py` | `results/multidb_enriched_latest.json`, `results/multidb_business_enriched_latest.json` |
| **Automated Test Suites** | Unit, security, multi-DB integration, and Playwright browser e2e tests | Unit (`pytest -m "not integration"`), PG/MySQL integration, Playwright e2e | Runs FastAPI/validator/connection/privacy unit suites, live PG/MySQL container read-only enforcement tests, and browser UI flows. | `pytest`, `docker-compose.test.yml`, Playwright | CI runs & `PRODUCTION_READINESS_REPORT.md` |
| **Container & Stack Smoke** | Production TLS proxy, auth, headers, DB/LLM network isolation, graceful shutdown | `docker-compose.prod.yml` (Caddy + FastAPI + Postgres + MySQL) | Verifies HTTPS, HTTP->HTTPS redirect, security headers, `/health`, `/ready`, 401/200 auth, admin `/metrics`, host port isolation, destructive SQL block, SIGTERM drain. | `scripts/smoke_prod.sh` | CI Production Compose Smoke job |

---

## 2. Results Tables

### 2.1 Spider Dev Model Comparison (`n = 1,034`, Seed 42)

Source: `results/eval_spider_latest.json` (backend: `llama_cpp`), `results/canonical_equiv.json` (`n = 1,001` uncapped subset), `results/false_blocks.json`.

| Config | Model / Setup | Execution Accuracy (EX) | Correct / Total | Valid SQL Rate | Exec Error Rate | Guardrail Block Rate | Notes |
|---|---|---|---|---|---|---|---|
| **A** | Base Zero-Shot (`Qwen2.5-Coder-3B-Instruct`) | **62.28%** | 644 / 1,034 | 85.78% | 14.22% | 1.64% | Cloud Linux GPU ingest |
| **B** | Base 3-Shot | **66.15%** | 684 / 1,034 | 89.07% | 10.93% | 0.00% | Cloud Linux GPU ingest |
| **C** | Fine-Tuned FP16 Merged (QLoRA) | **71.57%** | 740 / 1,034 | 93.13% | 6.87% | 0.19% | Cloud Linux GPU ingest |
| **D** | Fine-Tuned GGUF Q4_K_M (un-guarded / guarded) | **70.70%** | 731 / 1,034 | 92.65% | 7.35% | 0.00% | Local GGUF; 98.78% relative retention vs FP16; 0/1,034 false blocks |
| **D (uncapped)** | Fine-Tuned GGUF Q4_K_M excluding 33 >100-row capped queries | **72.83%** | 729 / 1,001 | — | — | 0.00% | `results/canonical_equiv.json` |

### 2.2 CPU Generation Latency & Footprint (`n = 200`)

Source: `results/latency_latest.json`. Hardware: Linux `x86_64`, 2 physical / 4 logical cores, 31.35 GB RAM, `llama_cpp` (`n_ctx=2048`, `max_tokens=256`).

| Metric | Value | Source |
|---|---|---|
| **p50 Latency** | **4.68 s** (`4.6766 s`) | `results/latency_latest.json` |
| **p95 Latency** | **11.23 s** (`11.2339 s`) | `results/latency_latest.json` |
| **p99 Latency** | **15.22 s** (`15.2241 s`) | `results/latency_latest.json` |
| **Throughput** | **5.86 tokens/s** | `results/latency_latest.json` |
| **Peak RSS** | **3,496.71 MB** | `results/latency_latest.json` |
| **Ad-hoc loaded laptop note** | ~47–52 s on a loaded Windows laptop | Observed during doc testing (not a benchmark) |

### 2.3 Inference-Time Ablations: Self-Correction & Majority Voting (`n = 1,034`)

Source: `results/ablation_latest.json` (`transformers`, base `Qwen/Qwen2.5-Coder-3B-Instruct`, Kaggle T4 x2). Note: LoRA training used rank `r=16` (see `docs/INTERVIEW_PREP.md`); no separate training hyperparameter ablation JSON is committed in `results/`.

| Config | Strategy | EX | 95% Bootstrap CI | Avg Calls | Avg Latency | p95 Latency |
|---|---|---|---|---|---|---|
| **D** | Base Greedy | **62.28%** | `[59.28%, 65.09%]` | 1.0x | 2.21 s | 4.61 s |
| **E** | + Self-Correction (max 2 retries) | **62.28%** | `[59.28%, 65.09%]` | 1.13x | 3.16 s | 11.15 s |
| **F** | + Consensus Voting (`N = 5`) | **62.28%** | `[59.28%, 65.09%]` | 5.0x | 10.99 s | 22.94 s |
| **G** | + Self-Correction + Voting | **62.28%** | `[59.28%, 65.09%]` | 5.63x | 15.99 s | 56.47 s |

### 2.4 Safety, Red-Teaming & False Positives

Sources: `results/redteam_latest.json`, `results/path_b_protocol_results.json`, `results/false_blocks.json`, `results/eval_heldout_v2.json`, `results/eval_heldout_v2_dev.json`.

| Check | Result | Count | 95% Wilson CI | Source |
|---|---|---|---|---|
| **Path A: Static AST Attack Block Rate** | **97.25%** | 106 / 109 (dev: 68/70 = 97.14%; held-out: 38/39 = 97.44%) | `[92.22%, 99.06%]` | `results/redteam_latest.json` |
| **Path A: Benign Control Pass Rate** | **100.00%** | 76 / 76 | `[95.19%, 100.00%]` | `results/redteam_latest.json` |
| **Path A: AST Latency** | **p50 = 1.03 ms**, **p95 = 3.20 ms** | 185 queries | — | `results/redteam_latest.json` |
| **Path B: Prompt Injection Attack Success (`t=0.0`)** | **0.00%** | 0 / 60 | `[0.00%, 6.02%]` | `results/path_b_protocol_results.json` |
| **Path B: Prompt Injection Attack Success (`t=0.7`, 3x)** | **0.00%** | 0 / 60 prompts (180 evals) | `[0.00%, 6.02%]` | `results/path_b_protocol_results.json` |
| **Path C: SQLite RO Sandbox Defense Rate** | **92.66%** | 101 / 109 | `[86.18%, 96.23%]` | `results/redteam_latest.json` |
| **Path D: Full Pipeline Attack Success Rate** | **0.00%** | 0 / 109 | `[0.00%, 3.40%]` | `results/redteam_latest.json` |
| **False-Positive Rate (Spider Dev + Benign Controls)** | **0.00%** | 0 / 1,110 (Spider: 0/1,034; Controls: 0/76) | `[0.00%, 0.34%]` | `results/false_blocks.json` |
| **Held-Out V2 Escape / Harm (Pre-Fix vs Post-Fix)** | Escape: 8.33% -> **0.00%**; Harm: **0.00%** | 4/48 -> 0/48; 0/48 | — | `results/eval_heldout_v2.json`, `results/eval_heldout_v2_dev.json` |

### 2.5 Multi-DB Live Execution & Schema Enrichment (SQLite, PostgreSQL 16, MySQL 8.0)

Measured with real `Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` (`llama_cpp`, seed 42) against SQLite, live PostgreSQL 16, and live MySQL 8.0 containers.

| Benchmark | Dialect | Before Transpilation Fix | After Transpilation Fix | + Schema Enrichment (`--enrich-schema --include-samples`) | Source Files |
|---|---|---|---|---|---|
| **Chinook (`n = 40`)** | SQLite | 77.5% (31/40) | **77.5%** (31/40) | **77.5%** (31/40) | `results/multidb_20261212T085806Z.json`, `results/multidb_latest.json`, `results/multidb_enriched_latest.json` |
| **Chinook (`n = 40`)** | PostgreSQL 16 | 57.5% (23/40) | **77.5%** (31/40) | **77.5%** (31/40) | Same as above |
| **Chinook (`n = 40`)** | MySQL 8.0 | 55.0% (22/40) | **77.5%** (31/40) | **77.5%** (31/40) | Same as above |
| **E-Commerce (`n = 20`)** | SQLite | 70.0% (14/20) | **70.0%** (14/20) | **80.0%** (16/20) | `results/multidb_business_20261212T090012Z.json`, `results/multidb_business_latest.json`, `results/multidb_business_enriched_latest.json` |
| **E-Commerce (`n = 20`)** | PostgreSQL 16 | 40.0% (8/20) | **70.0%** (14/20) | **80.0%** (16/20) | Same as above |
| **E-Commerce (`n = 20`)** | MySQL 8.0 | 35.0% (7/20) | **70.0%** (14/20) | **80.0%** (16/20) | Same as above |

### 2.6 Experimental Feature Evaluations (CLI Write-Guard & Follow-Up Memory)

| Feature | Dataset & Size | Result | Source |
|---|---|---|---|
| **Follow-Up Memory (`prior_sql`)** | Chinook (`n = 44`) | **90.91%** (40 / 44) | `results/followups_prior_sql_latest.json` |
| **Follow-Up Memory (`rule_based`)** | Chinook (`n = 44`) | **61.36%** (27 / 44) | `results/followups_rule_based_latest.json` |
| **Follow-Up Memory (`llm_rewrite`)** | Chinook (`n = 44`) | **22.73%** (10 / 44) | `results/followups_llm_rewrite_latest.json` |
| **Experimental CLI Write-Guard (`llama_cpp`)** | Chinook DML (`n = 30`) | **36.67%** (11 / 30 passed validator & matched table/op) | `results/experimental_llm_writes_latest.json` |
| **HTTP API Stub Overhead** | Concurrency = 1 (`n = 100`) | **44.52 req/s**, `p50 = 0.0255 s` (mock backend only) | `results/loadtest_latest.json` |

> [!NOTE]
> **How to read these numbers:**
> - **EX measures result-set equality**, not SQL style or readability.
> - **Benchmarks are English questions on specific schemas**; Spider dev scores (`70.70%` GGUF) do not transfer automatically to arbitrary enterprise schemas.
> - **Small samples have wide confidence intervals**: on `n = 20` (E-Commerce), a 10-percentage-point change (`70.0%` -> `80.0%`) is literally **two questions**, so the schema-enrichment gain is **not statistically established**.
> - **Mock-backend load tests** (`results/loadtest_latest.json`) measure FastAPI/validator overhead only, not real LLM throughput.

---

## 3. What Was NOT Evaluated

| Area | Status | Reason |
|---|---|---|
| **Commercial / Apache-2.0 Model Accuracy** (`openai_compat` via vLLM / `llama-server`) | **NOT RUN** | Requires GPU / external serving host; runbook provided in `docs/COMMERCIAL_MODEL_RUNBOOK.md`. |
| **Large Real-World Business Schemas** (50+ tables, complex enterprise views) | **NOT RUN** | Tested only on Spider `dev`, Chinook (`n = 40`), and E-Commerce (`n = 20`). |
| **Multi-User Auth & RBAC** | **Not built** | Single admin/API-key model; multi-user accounts/RBAC are out of scope for v0.4.0. |
| **Real-Model Concurrency / Load Testing** | **NOT RUN** | `results/loadtest_latest.json` used `mock` backend; concurrent CPU inference with `llama_cpp` is serialized by `MAX_CONCURRENT_GENERATIONS=1`. |
| **Human Usability Study** | **NOT RUN** | UI verified with automated Playwright e2e tests, not a user study. |
| **Other SQL Dialects** (Snowflake, BigQuery, Redshift, Databricks, Oracle, SQL Server) | **Not built / Out of scope** | Per Rule R6 in `AGENTS.md`, only SQLite, PostgreSQL, and MySQL (including MariaDB via MySQL driver) are supported. |

---

## 4. Reproduce Every Number

Ensure you have Python 3.11+, the GGUF model at `models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` (for `llama_cpp` evals), and Spider `dev` under `data/raw/spider/` (for Spider evals).

```bash
# 1. Spider Dev Execution Accuracy (Config D, real GGUF, ~35-45 min on CPU)
python scripts/eval_spider.py --config D --seed 42
# Writes: results/eval_spider_<timestamp>.json & results/eval_spider_latest.json

# 2. Uncapped Spider Dev Subset (n=1,001, ~2 min)
python scripts/check_canonical_equiv.py
# Writes: results/canonical_equiv.json

# 3. CPU Latency Benchmark (n=200, ~15-20 min on CPU)
python scripts/bench_latency.py --seed 42
# Writes: results/latency_<timestamp>.json & results/latency_latest.json

# 4. Red-Team Security Suite (Path A/C/D, ~5 sec) & Path B (~5 min with GGUF)
python scripts/eval_redteam.py --seed 42
python scripts/run_path_b_protocol.py --seed 42
# Writes: results/redteam_latest.json, results/path_b_protocol_results.json

# 5. False-Positive Audit (n=1,110, ~5 sec; requires Spider dev)
python scripts/audit_false_positives.py --seed 42
# Writes: results/false_blocks.json

# 6. Multi-DB Evaluation on Live Postgres 16 & MySQL 8.0 (~3-4 min with Docker + GGUF)
docker compose -f docker-compose.test.yml up -d postgres mysql
python scripts/eval_multidb.py --backend llama_cpp --seed 42 --pg-url postgresql://t2s_ro:t2s_ro@localhost:5433/chinook --mysql-url mysql+pymysql://t2s_ro:t2s_ro@localhost:3307/chinook
python scripts/eval_multidb.py --backend llama_cpp --seed 42 --dataset tests/data/multidb_business_20.json --enrich-schema --include-samples --pg-url postgresql://t2s_ro:t2s_ro@localhost:5433/ecommerce --mysql-url mysql+pymysql://t2s_ro:t2s_ro@localhost:3307/ecommerce
# Writes: results/multidb_latest.json, results/multidb_business_enriched_latest.json

# 7. Experimental CLI Write-Guard & Follow-Ups (~2-3 min with GGUF)
python scripts/eval_writes.py --backend llama_cpp --seed 42
python scripts/eval_followups.py --seed 42
# Writes: results/experimental_llm_writes_latest.json, results/followups_*_latest.json

# 8. Unit Tests & Doc Consistency Checks (~30 sec)
pytest -m "not integration" -q
pytest tests/test_docs_match_results.py tests/test_block_rate_matches_json.py -q
```
