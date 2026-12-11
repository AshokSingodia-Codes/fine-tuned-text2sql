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
