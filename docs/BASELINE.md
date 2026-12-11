# Baseline Verification (`prod-readiness` Phase 0)

- **Branch:** `prod-readiness` (branched from `main` at `2b124e0`)
- **Date:** 2026-12-11
- **Host Environment:** Windows 11 AMD64, Python 3.12.3 (`.venv`), no local Docker daemon (`docker` command unavailable)

## Baseline Command Outputs

| Check | Command | Result |
|---|---|---|
| Unit & Integration Suite | `pytest -q` | **135 passed, 2 skipped** (live PG/MySQL container tests skipped without Docker) |
| Ruff Lint | `ruff check .` | **All checks passed!** (0 errors) |
| Ruff Format | `ruff format --check src tests scripts run.py` | **152 files already formatted** (0 unformatted) |
| Secret Scan | `python scripts/scan_secrets.py` | **PASS: Zero secrets detected across tracked repository files.** |
| Phase 2 / Security Gate | `python scripts/check_phase2.py` | **ALL 10 CHECKS PASS** (135 tests, 1,000 Hypothesis fuzz samples, policy SHA matched) |
| Docker Availability | `docker --version` | **Not installed** (`docker` command not recognized on host) |
