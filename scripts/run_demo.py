"""One-command interview demo launcher: starts PG/MySQL, seeds Chinook & E-Commerce, warms model."""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, check=check)


def main() -> int:
    """Start Docker PG/MySQL, seed Chinook + E-Commerce, warm model, and launch Workbench."""
    parser = argparse.ArgumentParser(description="Start live Text-to-SQL Workbench demo stack.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--mock", action="store_true", help="Offline fallback with MockBackend")
    parser.add_argument("--no-docker", action="store_true", help="Skip Docker PG/MySQL startup")
    args = parser.parse_args()

    env = os.environ.copy()
    env.setdefault("ENV", "development")
    env.setdefault("DISABLE_AUTH", "true")
    env.setdefault("DB_DIR", "db/seeds")

    gguf = Path("models/Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf")
    if args.mock:
        env["MODEL_BACKEND"] = "mock"
        print("[DEMO] MOCK MODE ENABLED (offline fallback — SQL is fake, not from LLM)")
    elif gguf.exists():
        env["MODEL_BACKEND"] = "llama_cpp"
        env["T2S_MODEL_PATH"] = str(gguf)
        print(f"[DEMO] Using local GGUF model: {gguf}")
    else:
        env["MODEL_BACKEND"] = "mock"
        print("[DEMO] GGUF not found; falling back to MOCK MODE (run with --mock explicitly).")

    if not args.no_docker:
        print("[1/3] Starting PostgreSQL & MySQL containers...")
        _run(
            [
                "docker",
                "compose",
                "-f",
                "docker-compose.test.yml",
                "up",
                "-d",
                "--wait",
                "postgres",
                "mysql",
            ]
        )
        time.sleep(2)
        print("[2/3] Seeding Chinook and E-Commerce into PostgreSQL & MySQL...")
        pg_chinook = "postgresql://t2s:t2s_test_password@127.0.0.1:5432/chinook"
        my_chinook = "mysql://t2s:t2s_test_password@127.0.0.1:3306/chinook"
        my_admin = "mysql://root:t2s_root_password@127.0.0.1:3306/chinook"
        _run(
            [
                sys.executable,
                "scripts/seed_multidb.py",
                "--sqlite",
                "db/seeds/chinook.sqlite",
                "--pg-url",
                pg_chinook,
                "--mysql-url",
                my_chinook,
                "--mysql-admin-url",
                my_admin,
                "--apply-ro-roles",
            ]
        )
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "docker-compose.test.yml",
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                "t2s",
                "-d",
                "chinook",
                "-c",
                "CREATE DATABASE ecommerce;",
            ],
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "docker-compose.test.yml",
                "exec",
                "-T",
                "mysql",
                "mysql",
                "-uroot",
                "-pt2s_root_password",
                "-e",
                "CREATE DATABASE IF NOT EXISTS ecommerce; GRANT ALL PRIVILEGES ON ecommerce.* TO 't2s'@'%'; FLUSH PRIVILEGES;",
            ],
            capture_output=True,
            text=True,
        )
        pg_ecom = "postgresql://t2s:t2s_test_password@127.0.0.1:5432/ecommerce"
        my_ecom = "mysql://t2s:t2s_test_password@127.0.0.1:3306/ecommerce"
        _run(
            [
                sys.executable,
                "scripts/seed_multidb.py",
                "--sqlite",
                "db/seeds/ecommerce.sqlite",
                "--pg-url",
                pg_ecom,
                "--mysql-url",
                my_ecom,
            ]
        )
        env["T2S_PROD_PG_URL"] = f"chinook_pg={pg_chinook},ecommerce_pg={pg_ecom}"
        env["T2S_PROD_MYSQL_URL"] = f"chinook_mysql={my_chinook},ecommerce_mysql={my_ecom}"

    print("[3/3] Warming up service and starting Workbench...")
    print("=" * 64)
    print(f"  Workbench URL : http://127.0.0.1:{args.port}")
    print(f"  API Docs      : http://127.0.0.1:{args.port}/docs")
    print(f"  Auth          : DISABLE_AUTH=true (dev demo mode)")
    print("  Preloaded DBs : chinook, ecommerce (SQLite + Postgres + MySQL)")
    print("=" * 64)

    os.execvpe(
        sys.executable,
        [
            sys.executable,
            "-m",
            "uvicorn",
            "t2s.serving.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(args.port),
        ],
        env,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
