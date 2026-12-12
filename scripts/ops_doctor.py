"""Operational preflight doctor: checks Docker, env vars, DB reachability, model, and disk."""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Callable


def run_ops_doctor(print_fn: Callable[[str], None] = print) -> int:
    """Run operational readiness checks across Docker, env, DB, model, and disk space."""
    issues = 0

    # 1. Disk space (>= 2.0 GB free)
    usage = shutil.disk_usage(".")
    free_gb = usage.free / (1024**3)
    if free_gb >= 2.0:
        print_fn(f"[OK]   Disk free: {free_gb:.1f} GB")
    else:
        print_fn(f"[WARN] Low disk space: {free_gb:.1f} GB free (recommend >= 2.0 GB)")

    # 2. Docker CLI
    docker_bin = shutil.which("docker")
    if docker_bin:
        res = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True)
        if res.returncode == 0:
            print_fn(f"[OK]   Docker Compose: {res.stdout.strip()}")
        else:
            print_fn("[WARN] Docker installed but daemon/compose not responding")
    else:
        print_fn("[WARN] Docker CLI not found (required only for containerized deployment)")

    # 3. Environment variables
    env_mode = os.getenv("ENV", "development").strip().lower()
    if env_mode == "production":
        for var in ("API_KEY", "ADMIN_API_KEY", "CONNECTION_ENC_KEY"):
            if os.getenv(var, "").strip():
                print_fn(f"[OK]   {var} is set")
            else:
                print_fn(f"[FAIL] {var} is missing in ENV=production")
                issues += 1
    else:
        print_fn(f"[OK]   ENV={env_mode} (dev defaults allowed)")

    # 4. Model endpoint or local GGUF
    backend = os.getenv("MODEL_BACKEND", "auto").strip().lower()
    if backend == "openai_compat":
        base = os.getenv("OPENAI_API_BASE", "http://localhost:8001/v1").rstrip("/")
        try:
            import requests

            r = requests.get(f"{base}/models", timeout=3.0)
            if r.status_code == 200:
                print_fn(f"[OK]   Model endpoint reachable: {base}/models")
            else:
                print_fn(f"[FAIL] Model endpoint returned HTTP {r.status_code}: {base}/models")
                issues += 1
        except Exception as exc:
            print_fn(f"[FAIL] Model endpoint unreachable ({base}): {exc}")
            issues += 1
    else:
        gguf = Path(os.getenv("T2S_MODEL_PATH") or "models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf")
        if gguf.exists():
            print_fn(f"[OK]   Local GGUF present: {gguf}")
        else:
            print_fn(f"[INFO] Local GGUF not downloaded yet ({gguf}); mock or download on start")

    # 5. Bundled SQLite DB reachability
    chinook = Path("db/seeds/chinook.sqlite")
    if chinook.exists():
        conn = sqlite3.connect(f"file:{chinook.resolve().as_posix()}?mode=ro", uri=True)
        cnt = conn.execute("SELECT COUNT(*) FROM Artist").fetchone()[0]
        conn.close()
        print_fn(f"[OK]   Chinook SQLite reachable ({cnt} artists)")
    else:
        print_fn("[FAIL] db/seeds/chinook.sqlite missing")
        issues += 1

    return 1 if issues > 0 else 0


if __name__ == "__main__":
    sys.exit(run_ops_doctor())
