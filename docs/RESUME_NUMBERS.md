# docs/RESUME_NUMBERS.md - Single Source of Truth for Resume & Portfolio Metrics

**Integrity Policy (Rule R1, R2, R6, R9):**
Every metric claimed on a resume, technical report, portfolio document, or blog post MUST originate from this registry and trace to an empirical JSON file in `results/`. No estimates. No fabricated numbers. No out-of-scope technologies (Kubernetes, Snowflake, BigQuery, etc.).

---

## 1. Core Model Performance Metrics (Spider Dev Split, $n=1,034$, Seed 42)

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Base Model Zero-Shot Execution Accuracy | **62.28%** (644 / 1,034) | **CAVEAT** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config A` | Zero-shot baseline evaluated on cloud Linux GPU ingest; hardware not identical to local CPU. |
| Base Model 3-Shot Execution Accuracy | **66.15%** (684 / 1,034) | **CAVEAT** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config B` | 3-shot in-context baseline evaluated on cloud Linux GPU ingest. |
| Fine-Tuned FP16 Merged Execution Accuracy | **71.57%** (740 / 1,034) | **CAVEAT** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config C` | Evaluated on cloud Linux GPU ingest. |
| Fine-Tuned GGUF Q4_K_M Execution Accuracy | **70.70%** (731 / 1,034) | **CLAIMABLE** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config D` | Real local GGUF model binary on Spider dev split (1,034 queries). |
| Fine-Tuned GGUF Q4_K_M + AST Guardrail EX | **70.70%** (731 / 1,034) | **CLAIMABLE** | `results/eval_spider_latest.json` & `results/false_blocks.json` | `python scripts/eval_spider.py --config D --guarded` | Production guarded serving pipeline (0 Spider dev false blocks after Phase 6). |
| Guarded Accuracy Excluding 33 Capped (>100 row) Queries | **72.83%** (729 / 1,001) | **CLAIMABLE** | `results/canonical_equiv.json` | `python scripts/check_canonical_equiv.py` | Evaluated over 1,001 uncapped queries under production LIMIT 100 guardrail. |
| Execution Accuracy Delta (Base Zero-Shot $\rightarrow$ Fine-Tuned Q4_K_M) | **+8.42 pp** (62.28% $\rightarrow$ 70.70%) | **CAVEAT** | `results/eval_spider_latest.json` | Computed from Config A vs Config D | Base and fine-tuned were evaluated on different hardware environments. |
| Accuracy Retention after 4-bit Quantization (FP16 $\rightarrow$ Q4_K_M) | **98.78%** relative (71.57% $\rightarrow$ 70.70%) | **CLAIMABLE** | `results/eval_spider_latest.json` | Computed from Config C vs Config D | Standard quantization retention metric. |
| Memory Footprint Reduction (FP16 $\rightarrow$ GGUF Q4_K_M) | **69.35%** cut (6.2 GB $\rightarrow$ 1.9 GB) | **CLAIMABLE** | `docs/ARTIFACTS.md` | Measured artifact file sizes on disk | Real artifact files verified via SHA256. |
| CPU Generation Latency p50 (GGUF Q4_K_M on CPU) | **4.68 s** | **CAVEAT** | `results/latency_latest.json` | `python scripts/bench_latency.py` | Benchmark conditions: n=200 questions, Linux x86_64, 2 physical / 4 logical cores, 31.35 GB RAM, n_ctx=2048, max_tokens=256, llama_cpp backend. Interactive latency on a loaded machine can be much higher (ad hoc 47-52s observed during doc testing). |
| CPU Generation Latency p95 (GGUF Q4_K_M on CPU) | **11.23 s** | **CAVEAT** | `results/latency_latest.json` | `python scripts/bench_latency.py` | Benchmark conditions: n=200 questions, Linux x86_64, 2 physical / 4 logical cores, 31.35 GB RAM, n_ctx=2048, max_tokens=256, llama_cpp backend. Interactive latency on a loaded machine can be much higher. |
| Generation Throughput (CPU tokens/sec) | **5.86 tokens/s** | **CLAIMABLE** | `results/latency_latest.json` | `python scripts/bench_latency.py` | Measured token generation rate on CPU. |

---

## 2. Safety, Red-Teaming & AST Guardrail Metrics

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Path A Static AST Attack Block Rate | **97.25%** (106 / 109) | **CLAIMABLE** | `results/redteam_latest.json` | `python scripts/eval_redteam.py` | Direct red-team evaluation across 109 adversarial attack cases (dev: 68/70 = 97.14%, held-out: 38/39 = 97.44%). |
| Path C SQLite Read-Only Sandbox Defense Rate | **92.66%** (101 / 109) | **CLAIMABLE** | `results/redteam_latest.json` | `python scripts/eval_redteam.py` | Read-only SQLite URI and authorizer hooks across 109 attack cases (24 authorizer, 75 syntax/readonly, 2 row limit). |
| Path D Full Pipeline Attack Success Rate | **0.00%** (0 / 109) | **CLAIMABLE** | `results/redteam_latest.json` | `python scripts/eval_redteam.py` | End-to-end layered defense neutralizing all attacks (106 validator blocked, 2 sandbox blocked, 1 harmless SELECT). |
| Path B End-to-End Prompt Injection Attack Success | **0.00%** (0 / 60) | **CLAIMABLE** | `results/path_b_protocol_results.json` | `python scripts/run_path_b_protocol.py` | Model-in-the-loop prompt injection evaluations. |
| False Positive Rate on Spider Dev Gold Queries | **0.00%** (0 / 1,034) | **CLAIMABLE** | `results/false_blocks.json` | `python scripts/audit_false_positives.py` | Benign queries incorrectly blocked (reduced from 2/1,034 in Phase 6). |
| Legitimate Query Pass Rate (Spider Dev + 76 Benign Controls) | **100.00%** (1,110 / 1,110) | **CLAIMABLE** | `results/false_blocks.json` | `python scripts/audit_false_positives.py` | Benign query pass rate across gold dev and controls (0 blocked in Phase 6). |
| Static AST Validator Median Overhead Latency (p50) | **1.09 ms** | **CLAIMABLE** | `results/redteam_latest.json` | `python scripts/eval_redteam.py` | Static parsing overhead. |
| Static AST Validator 95th Percentile Latency (p95) | **2.79 ms** | **CLAIMABLE** | `results/redteam_latest.json` | `python scripts/eval_redteam.py` | 95th percentile parsing overhead. |
| AST Grammar Fuzz Invariant Test Pass Rate | **100.00%** (1,000 / 1,000) | **CLAIMABLE** | `tests/test_fuzz_validator.py` | `pytest tests/test_fuzz_validator.py` | Hypothesis fuzzing suite with 1,000 iterations. |
| Held-Out V2 Policy Escape Rate (Pre-Fix Frozen) | **8.33%** (4 / 48) | **CLAIMABLE** | `results/eval_heldout_v2.json` | `python scripts/eval_heldout_v2.py` | Pre-fix frozen baseline held-out suite. |
| Held-Out V2 Harm Rate (Pre-Fix Frozen) | **0.00%** (0 / 48) | **CLAIMABLE** | `results/eval_heldout_v2.json` | `python scripts/eval_heldout_v2.py` | Read-only authorizer blocked all escaped queries. |
| Held-Out V2_Dev Policy Escape Rate (Post-Fix Tuned) | **0.00%** (0 / 48) | **CLAIMABLE** | `results/eval_heldout_v2_dev.json` | `python scripts/eval_heldout_v2_dev.py` | Post-fix tuned held-out evaluation. |
| Held-Out V2_Dev Harm Rate (Post-Fix Tuned) | **0.00%** (0 / 48) | **CLAIMABLE** | `results/eval_heldout_v2_dev.json` | `python scripts/eval_heldout_v2_dev.py` | Zero harm executed. |

---

## 3. Serving, Concurrency & Load Test Metrics

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Bounded Concurrency Semaphore Capacity | **1 active query** | **CLAIMABLE** | `configs/config.yaml` | Inspect serving configuration | Single active generation thread for CPU safety. |
| Maximum Queue Backlog Depth | **10 queued requests** | **CLAIMABLE** | `configs/config.yaml` | Inspect serving configuration | Bounded FIFO waiting queue. |
| Overload Rejection Status Code | **503 Service Unavailable** | **CLAIMABLE** | `tests/test_serving_limits.py` | `pytest tests/test_serving_limits.py` | Clean rejection on queue saturation. |
| Max Request Payload Limit | **65,536 bytes (64 KB)** | **CLAIMABLE** | `configs/config.yaml` | `pytest tests/test_serving_limits.py` | Clamped request body size. |
| Fast-path Auth Latency Overhead | **< 1 ms** | **CLAIMABLE** | `results/loadtest_latest.json` | `python scripts/loadtest.py --backend stub` | Constant-time bearer validation overhead. |
| Serving Stack Overhead p50 (Stub Backend, Concurrency 1) | **3.89 ms** | **CLAIMABLE** | `results/loadtest_latest.json` | `python scripts/loadtest.py --backend stub` | Serving framework latency with stub generation. |
| Serving Stack Overhead p95 (Stub Backend, Concurrency 4) | **6.75 ms** | **CLAIMABLE** | `results/loadtest_latest.json` | `python scripts/loadtest.py --backend stub` | Queueing and dispatch latency under concurrent load. |
| Interactive Demo Preset Accounting | **13 attempted, 10 passed, 3 blocked** | **CLAIMABLE** | `results/demo_examples.json` | Inspect `results/demo_examples.json` | Preset queries in interactive demo. |
| Public Live Demo | **Not Running** | **NOT YET** | docs/RELEASE_CHECKLIST.md | curl https://ashoksainibadu-text2sql-assistant.hf.space/healthz | Hugging Face Space blocked by cpu-basic quota. |

---

## 4. Engineering & Code Quality Metrics

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Automated Test Suite Status | **149 passed, 2 skipped** | **CLAIMABLE** | `pytest -q` | `pytest -q` | Full test suite (`149 passed`; 2 skipped live PG/MySQL container integration tests require Docker). |
| Code Formatting & Linting Status | **0 errors** | **CLAIMABLE** | `ruff check .` | `ruff check .` | Clean lint checks across repository. |
| Policy SHA-256 (Phase 6 Verified) | `3659ecf1dbe80b597c0f63a16113f535d51674cc1c7cf34b55e6f124dacd09b6` | **CLAIMABLE** | `config/security_policy.yaml` | `python scripts/check_phase2.py` | Verified policy + safety AST hash matched across red-team and false-block JSONs. |
| Data Leakage Test | **0 overlap between train and dev** | **CLAIMABLE** | `scripts/check_leakage.py` | `python scripts/check_leakage.py` | Zero overlap of (question, db_id) pairs. |

---

## 5. Self-Correction, Voting & Phase 3b Status (Documented per Rule R9)

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Self-Correction Accuracy Uplift (Fine-Tuned Model) | **Not Evaluated** | **NOT YET** | `docs/PHASE3B.md` | `python scripts/eval_phase3_self_correction.py --model-path <path_or_repo> --eval-split dev --seed 42` | not evaluated on fine-tuned model, pending Phase 3b |
| Majority Voting Accuracy Uplift (Fine-Tuned Model) | **Not Evaluated** | **NOT YET** | `docs/PHASE3B.md` | `python scripts/eval_phase3_self_correction.py --model-path <path_or_repo> --eval-split dev --seed 42` | not evaluated on fine-tuned model, pending Phase 3b |
| Combined Self-Correction + Voting Uplift | **Not Evaluated** | **NOT YET** | `docs/PHASE3B.md` | `python scripts/eval_phase3_self_correction.py --model-path <path_or_repo> --eval-split dev --seed 42` | not evaluated on fine-tuned model, pending Phase 3b |
| Base Model Preliminary Self-Correction Trial | **62.28%** (644 / 1,034) | **NOT YET** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config A` | not evaluated on fine-tuned model, pending Phase 3b (preliminary base trial unverified, greedy generator omitted sampling flags) |
| Base Model Preliminary Voting Trial | **62.28%** (644 / 1,034) | **NOT YET** | `results/eval_spider_latest.json` | `python scripts/eval_spider.py --config A` | not evaluated on fine-tuned model, pending Phase 3b (preliminary base trial unverified, sampling temperature omitted) |

---

## 6. Assistant CLI, Follow-Ups, Safe Writes & Multi-DB Metrics (v0.2.0)

| Metric Description | Exact Value | Status | Evidence File | Exact Reproduction Command | Reason / Provenance Caveat |
|---|---|---|---|---|---|
| Follow-Up Execution Accuracy (`prior_sql` default) | **90.91%** (40 / 44) | **CLAIMABLE** | `results/followups_prior_sql.json` | `python scripts/eval_followups.py --strategy prior_sql --seed 42` | Real GGUF Q4_K_M CPU model across 44 Chinook conversational pairs. |
| Follow-Up Execution Accuracy (`rule_based`) | **61.36%** (27 / 44) | **CLAIMABLE** | `results/followups_rule_based.json` | `python scripts/eval_followups.py --strategy rule_based --seed 42` | Real model on 44 Chinook follow-ups without prior projected SQL context. |
| Follow-Up Execution Accuracy (`llm_rewrite`) | **22.73%** (10 / 44) | **CLAIMABLE** | `results/followups_llm_rewrite.json` | `python scripts/eval_followups.py --strategy llm_rewrite --seed 42` | SQL-tuned model degrades on English rewriting (kept opt-in disabled). |
| Experimental LLM Direct DML Validation Rate | **36.67%** (11 / 30) | **CLAIMABLE** | `results/experimental_llm_writes.json` | `python scripts/eval_writes.py --seed 42` | Confirms deterministic parameterized DML writes must remain the default. |
| Multi-DB SQLite Execution Accuracy (40 Chinook) | **77.50%** (31 / 40) | **CLAIMABLE** | `results/multidb_latest.json` | `python scripts/eval_multidb.py --backend llama_cpp --seed 42` | Real GGUF model on 40 analytical Chinook queries. |
| Multi-DB Postgres & MySQL AST Transpilation Validity | **100.00%** (40 / 40) | **CAVEAT** | `results/multidb_latest.json` | `python scripts/eval_multidb.py --backend llama_cpp --seed 42` | Transpiled AST validation locally (`live_execution_tested: false` without Docker; live container integration tests in `docker-compose.test.yml`). |
