# Troubleshooting Guide

- **`Connection failed` when connecting to a DB on your own machine from Docker:** Use `host.docker.internal` instead of `localhost` or `127.0.0.1` as the Host.
- **HTTP `401` / `403` in Workbench:** Enter `API_KEY` in the header `X-API-Key` box (or `ADMIN_API_KEY` in the Connection modal when `ENV=production`). Keys expire from `sessionStorage` after 30 minutes.
- **`External model endpoint ... is blocked by default`:** Set `ALLOW_EXTERNAL_MODEL=true` in `.env` if you intentionally want to send schema DDL to a remote `OPENAI_API_BASE`.
- **Slow first query (~47s on CPU):** The 1.9 GB GGUF model loads lazily on first request; subsequent queries run faster, or use `python scripts/run_demo.py --mock` for UI-only demos.
- **`Public host IP is blocked by default`:** Set `ALLOW_PUBLIC_DB_HOSTS=true` (and optionally `DB_HOST_ALLOWLIST`) in `.env` to connect to cloud-hosted databases.
