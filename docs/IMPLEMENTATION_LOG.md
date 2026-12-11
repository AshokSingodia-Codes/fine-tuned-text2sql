# Implementation Log — Natural-Language Database Assistant

Tracking phase-by-phase execution of the implementation plan on branch `main`.
All numbers are observed outputs from commands run on this machine (Rule R1/R2).

---

## Phase 0: Baseline (No Code Changes to `src/t2s/`)

- **Date:** 2026-12-11
- **Base Commit:** `ee42f9e`
- **Machine / OS:** Windows 11 AMD64, Python 3.12.3 (`.venv`), `12th Gen Intel(R) Core(TM) i5-1235U`, Docker not installed locally.
- **Model Weights:** `models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` (`1,929,902,592` bytes, ~1.93 GB).

### 1. Environment & Dependency Findings
- `llama-cpp-python==0.3.38` (latest `py3-none-win_amd64` CPU wheel from abetlen index) raised `OSError: [WinError -1073741795] Windows Error 0xc000001d` (illegal instruction) on `12th Gen Intel(R) Core(TM) i5-1235U`.
- Installing `llama-cpp-python==0.3.19` (`cp312-cp312-win_amd64.whl` from `https://abetlen.github.io/llama-cpp-python/whl/cpu`) resolved the crash and loaded the GGUF model cleanly.

### 2. Baseline Verification Results
- `ruff check .`: `All checks passed!` (0 errors).
- `ruff format --check .`: 5 pre-existing unformatted files (`scripts/make_report.py`, `scripts/scan_secrets.py`, `tests/test_block_rate_matches_json.py`, `tests/test_fuzz_validator.py`, `tests/test_mock_guard.py`), 150 already formatted.
- `scripts/scan_secrets.py`: `PASS: Zero secrets detected across tracked repository files.`
- `pytest` (with `llama-cpp-python==0.3.19`):
  - `pytest -q --ignore=tests/test_mock_guard.py --ignore=tests/test_fuzz_validator.py --ignore=tests/test_parser_differential.py`: **79 passed** in 43.89s (includes `test_real_model_inference`).
  - `pytest tests/test_parser_differential.py tests/test_fuzz_validator.py -q`: **5 passed** in 38.77s.
  - `pytest tests/test_mock_guard.py -k test_mock_backend_smoke_output_directory -v`: **1 passed** in 1.27s.
  - Known baseline bug observed: `tests/test_mock_guard.py::test_mock_backend_limit_rejection` invokes `scripts/eval_spider.py --backend mock` without `--limit`; when `data/raw/spider/dev.json` is present locally, `eval_spider.py` runs all 7 configs over 1,034 questions before checking the mock-limit guard.

### 3. Real-Model CLI Baseline (15 Chinook Questions)
- **Script:** `python scripts/baseline_real_model_cli.py --seed 42`
- **Artifacts:** `results/baseline_real_model_cli.json`, `results/baseline_real_model_cli_latest.json`
- **Summary (`db/seeds/chinook.sqlite`, `llama_cpp` backend):**
  - Total questions: **15**
  - Allowed & executed cleanly: **15 / 15**
  - Non-empty rows returned: **15 / 15**
  - Fenced outputs (` ``` `): **0**
  - Prose-wrapped outputs: **0**
  - Multiple-statement outputs: **0**
  - Per-invocation wall time (includes process startup + model load + CPU inference): **31.71 s – 51.56 s**

---

## Phase 1: Honest, Installable, Robust Foundation

- **Date:** 2026-12-11
- **Key Changes:**
  - Killed silent mock fallback (`t2s/gen/model_resolver.py`, `t2s/gen/backends.py`, `t2s/serving/service.py`); raises `BackendLoadError` with actionable download/install instructions when weights or `llama-cpp-python` are unavailable. Mock is opt-in (`--mock` or `MODEL_BACKEND=mock`) and displays `MOCK MODE: SQL is fake, not from the model`.
  - Fixed misleading `consensus_score: "1/1"` when consensus is off (`t2s/serving/schemas.py`, `t2s/serving/service.py`).
  - Added CWD-independent model resolver + HF Hub download helper (`Ashoksainibadu/fine-tuned-text2sql`), replaced stale HF repo references (`tests/test_hf_repo_id.py`).
  - Made package cleanly installable via `pyproject.toml` (`dependencies`, `[model]`, `[postgres]`, `[mysql]`, `[dev]`, `t2s` console script), rewrote imports `src.t2s` -> `t2s` across runtime, scripts, UI, and tests (leaving `src/t2s/train/` and `src/t2s/prompts.py` untouched).
  - Unified database path resolution in `t2s/db/resolve.py` (`.sqlite`, `.sqlite3`, `.db`, `.db3`, spaces, `~`, SQLite header + table check) and friendly CLI error messages (`--debug` for tracebacks).
  - Added `extract_sql` in `t2s/gen/postprocess.py` (strips markdown fences, leading prose, trailing prose/statements while preserving quoted semicolons) wired into single-pass, self-correction, and voting paths.
  - Fixed `scripts/eval_spider.py` and `scripts/bench_latency.py` mock-guard check ordering so `test_mock_guard.py` runs in ~1s locally even with raw Spider data present.
- **Verification:**
  - `pytest -q --ignore=tests/test_fuzz_validator.py --ignore=tests/test_parser_differential.py`: **100 passed**
  - `pytest tests/test_fuzz_validator.py tests/test_parser_differential.py -q`: **5 passed** (Total: **105 passed**)
  - `ruff check .`: All checks passed!
  - `t2s --db db/seeds/chinook.sqlite -q "How many artists are there?"`: returned `SELECT COUNT(*) FROM ARTIST` -> `275`.
  - `t2s --db "$TEMP/my phase1 data.sqlite3" --mock -q "Count rows"`: passed with visible `MOCK MODE` banner.

---

## Phase 2: Non-Technical CLI Experience

- **Date:** 2026-12-11
- **Key Changes:**
  - Implemented `~/.t2s/config.toml` saved-connection store (`t2s/cli/config_store.py`) with `0o600` file permissions and automatic plaintext password stripping (only `password_env` or interactive prompts allowed).
  - Implemented template-based starter question suggestions from live schema (`t2s/cli/suggestions.py`, zero LLM calls).
  - Implemented aligned ASCII result paging beyond 25 rows, 100-row cap messaging (`Showing first 100 rows; add a filter or ask for a count`), full schema viewer (`tables`, `columns`, `row counts`, `foreign keys`), and plain-English guardrail block reasons (`t2s/cli/display.py`).
  - Implemented `t2s doctor` diagnostics with fix-it hints (`t2s/cli/doctor.py`).
  - Added subcommands (`ask`, `connect`, `connections`, `use`, `schema`, `doctor`), interactive first-run picker/paste onboarding, and in-REPL slash commands (`/help`, `/schema`, `/sql [on|off]`, `/history`, `/clear`, `/undo`, `/exit`) in `t2s/cli/main.py`.
- **Verification:**
  - `pytest tests/test_phase2_cli.py -v`: **7 passed** (includes scripted terminal session `connect -> schema -> ask -> paging -> exit` and password-stripping checks).
  - `t2s doctor`: all 6 checks `[OK]` on local dev machine (`Python 3.12.3`, `sqlglot`, `huggingface_hub`, `llama_cpp 0.3.19`, `1.80 GB` GGUF, `chinook.sqlite`).
  - `t2s schema --db db/seeds/chinook.sqlite`: verified full 11-table output with columns, row counts, and FKs.

---

## Phase 3: Conversation Context and Follow-Ups

- **Date:** 2026-12-11
- **Key Changes:**
  - Added bounded `ConversationSession` (`max_turns=5`, stores max 3 sample rows, resets on `/clear` or DB switch) in `t2s/chat/session.py`.
  - Added `FollowUpResolver` strategy interface (`t2s/chat/followup.py`) supporting `rule_based`, `llm_rewrite`, and `prior_sql`, plus low-confidence clarifying prompts and transparent `Interpreting as: ...` output in the REPL.
  - Built 44-pair Chinook multi-turn dataset (`tests/data/followups_chinook.json`, 44/44 gold SQL verified executable) and `scripts/eval_followups.py`.
- **Measured Real-Model Results (`llama_cpp` Q4_K_M, `n=44`, `--seed 42`):**
  - `prior_sql`: **90.91% EX (40/44)**, 100.00% valid SQL, `177.02s` (`results/followups_prior_sql.json`) — **selected as default**.
  - `rule_based`: **61.36% EX (27/44)**, 97.73% valid SQL, `174.15s` (`results/followups_rule_based.json`).
  - `llm_rewrite`: **22.73% EX (10/44)**, 29.55% valid SQL, `308.97s` (`results/followups_llm_rewrite.json`) — SQL-tuned model degrades on English rewriting; documented in `docs/LIMITATIONS.md`.
- **Verification:**
  - `pytest tests/test_phase3_chat.py -v`: **7 passed** (includes scripted chain `Show customers from Germany` -> `how many are there?` -> `only those with an invoice over 5` -> `/clear` -> clarifying prompt).
  - Single-turn prompt builder (`src/t2s/prompts.py`) and one-shot execution path untouched (`git diff src/t2s/prompts.py` empty).

---

## Phase 4: Safe Write Operations (INSERT / UPDATE / DELETE)

- **Date:** 2026-12-11
- **Key Changes:**
  - Isolated write package `src/t2s/write/` (`intent.py`, `planner.py`, `backup.py`, `audit.py`, `coordinator.py`) completely separated from read-only `SQLValidator` and `SafeSQLExecutor`.
  - Opt-in only (`--allow-writes` or `allow_writes = true` per connection); disabled default returns `Changes are turned off. Restart with --allow-writes to modify data.`.
  - Rule-based intent classifier with fuzzy schema table matching and unconditional DDL refusal (`DROP`, `ALTER`, `CREATE TABLE`, `TRUNCATE`).
  - Guided INSERT with NOT NULL / UNIQUE / FK / type validation; UPDATE / DELETE target-row discovery via the SELECT-only read pipeline + primary-key / `rowid` parameterized `WHERE pk IN (?, ...)` builder + `sqlglot` AST defense-in-depth check.
  - Transactional before/after preview (`Apply this change? [y/N]`), high-risk count confirmation (>50 rows or >25% of table), table-name confirmation for unfiltered changes, SQLite online backup API snapshots (`~/.t2s/backups/`, max 10 retained) with `/undo` restore, and write audit logging.
- **Measured Experimental LLM DML Result (`scripts/eval_writes.py --seed 42`, `n=30`):**
  - `passed_validator`: **36.67% (11/30)** (`results/experimental_llm_writes.json`), confirming deterministic parameterized writes must remain the default.
- **Verification:**
  - `pytest tests/test_phase4_writes.py -v`: **6 passed** (unit + Chinook temp copy integration + FK rollback + `/undo` + acceptance transcript).

---

## Phase 5: Multi-Database Support and Schema Pruning

- **Date:** 2026-12-11
- **Key Changes:**
  - Added unified `DatabaseAdapter` / `SchemaModel` / `WriteSession` abstraction (`src/t2s/db/adapters/base.py`), wrapping SQLite byte-identically (`sqlite_adapter.py`) and adding PostgreSQL + MySQL support via SQLAlchemy Core + `psycopg`/`pymysql` (`sqlalchemy_adapter.py`).
  - Added SQLite -> target dialect transpilation with schema identifier casing preservation + dialect-aware AST validator (`sql_transpile.py`) blocking dangerous dialect functions (`pg_sleep`, `pg_read_file`, `load_file`, `benchmark`, etc.) and enforcing `SET TRANSACTION READ ONLY` + timeouts on Postgres/MySQL read sessions.
  - Added keyword + 1-hop FK schema pruning (`src/t2s/db/pruning.py`) triggering above ~1,200 estimated DDL tokens while leaving small schemas untouched.
  - Generalized `Text2SQLService.process_query_with_adapter`, `WriteCoordinator`, `t2s doctor`, `t2s schema`, `t2s ask`, and REPL to support `postgresql://` / `mysql://` URLs with env/prompted passwords (never persisted in plaintext).
  - Added `scripts/seed_multidb.py`, `docker-compose.test.yml`, `tests/data/multidb_chinook_40.json`, `scripts/eval_multidb.py`, `tests/test_phase5_multidb.py`, and `tests/test_multidb_integration.py`.
- **Measured Multi-DB Results (`scripts/eval_multidb.py --backend llama_cpp --seed 42`, `n=40` Chinook):**
  - SQLite EX: **77.5% (31/40)** (`109.08s`, `results/multidb_latest.json`).
  - PostgreSQL / MySQL transpile + dialect AST validation: **100.0% (40/40)** (`live_execution_tested: false` locally — Docker/PG/MySQL daemons not installed on Windows host; container tests in `docker-compose.test.yml`).
- **Verification:**
  - `pytest tests/test_phase5_multidb.py tests/test_multidb_integration.py -q`: **8 passed, 2 skipped** (SQLite + local SQLAlchemy adapter & write tests passed; live PG/MySQL server tests skipped because `T2S_TEST_PG_URL`/`T2S_TEST_MYSQL_URL` are unset on host).

---

## Phase 6: Validator False Blocks Fix and Verification

- **Date:** 2026-12-11
- **Key Changes:**
  - Saved pre-fix snapshots to `results/redteam_before_phase6.json` and `results/false_blocks_before_phase6.json`.
  - Updated `src/t2s/safety/validator.py`: mapped sqlglot AST keys (`timetostr` -> `strftime`, `tsordstotimestamp` under `TimeToStr` -> `strftime`, `rownumber` -> `row_number`, `denserank` -> `dense_rank`), excluded `exp.Exists` from function allowlist checking, and pruned nested `exp.Select` subqueries when computing per-branch join counts (keeping `max_joins_per_branch=4` intact so 5-join single-branch attack `DOS_D03` remains blocked).
  - Added regression assertions in `tests/test_validator.py`.
- **Before vs. After Red-Team & False-Block Audit (`--seed 42`):**
  - Path A Attack Block Rate: **106/109 (97.25%)** before -> **106/109 (97.25%)** after (zero drop).
  - Path A Benign Pass Rate: **71/76 (93.42%)** before -> **76/76 (100.00%)** after (`results/redteam_latest.json`).
  - False-Positive Audit (`n=1,110`): **7/1,110 (0.63% overall, 2/1,034 Spider dev)** before -> **0/1,110 (0.00% overall, 0/1,034 Spider dev)** after (`results/false_blocks.json`).
  - Held-Out Dev (`eval_heldout_v2_dev.py`): **46/48 (95.83%)** attack block, **24/24 (100.00%)** benign pass, **0/48 (0.00%)** escape/harm.
- **Verification:**
  - `scripts/check_phase2.py`: ALL 10 CHECKS PASS (**134 passed**, 1,000 Hypothesis fuzz iterations clean, `ruff check .` clean).

---

## Phase 7: Documentation, CI Matrix, Final E2E Acceptance, and v0.2.0 Release

- **Date:** 2026-12-11
- **Key Changes:**
  - Updated `scripts/make_readme_tables.py` so guarded EX (`70.70%` = `731 / 1,034`), Spider dev FPR (`0.00%` = `0 / 1,034`), and legitimate query pass rate (`100.00%` = `1,110 / 1,110`) pull dynamically from `results/false_blocks.json`.
  - Updated `README.md`, `docs/LOCAL_INSTALL.md`, `docs/QUICKSTART_WINDOWS.md`, and `docs/USER_GUIDE.md` around the three-command path (`pip install ".[model]"` -> `t2s doctor` -> `t2s`), documented Windows `llama-cpp-python==0.3.19` wheel pinning, follow-up resolution, transactional writes + `/undo`, PostgreSQL/MySQL adapters + schema pruning, and removed stale mock defaults.
  - Updated `docs/RESUME_NUMBERS.md` with post-Phase-6 red-team/FPR provenance and new CLI/follow-up/write/multi-DB evaluation metrics.
  - Expanded `.github/workflows/ci.yml` to run lint + secret scans, cross-OS unit tests (`ubuntu-latest`, `macos-latest`, `windows-latest`), safety coverage + `check_phase2.py`, Docker Compose Postgres+MySQL integration (`docker-compose.test.yml`), Docker image smoke test, and optional `workflow_dispatch` real-model E2E smoke test.
  - Formatted all source, test, and script Python files (`ruff format --check src tests scripts run.py` clean).
- **Final End-to-End Acceptance Verification:**
  - `t2s doctor --db db/seeds/chinook.sqlite`: 6/6 checks `[OK]` (`Python 3.12.3`, `sqlglot 30.21.0`, `huggingface_hub 1.33.0`, `llama_cpp 0.3.19`, `1.80 GB` GGUF, `chinook.sqlite` 11 tables).
  - `t2s ask "How many customers are there?" --db db/seeds/chinook.sqlite --json`: real model generated `SELECT count(*) FROM CUSTOMER`, returned `[[59]]`.
  - Scripted real-model REPL on temp `.db` copy with spaces (`my chinook data.db`): `Show customers from Germany` -> `how many are there?` (`Interpreting as: How many customers from Germany are there?` -> `4`) -> write decline (rolled back) -> write confirm (`E2E Accept Band`) -> `/undo` (`y`, restored artist count back to `275`) -> missing `--model` error exit code `1` with actionable download hint.
  - `git diff ffbe00a..HEAD -- src/t2s/train/ src/t2s/prompts.py`: zero changes.






