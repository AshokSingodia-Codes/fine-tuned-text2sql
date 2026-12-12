# Self-Hosted Production Deployment Guide

## 1. Architecture

```mermaid
flowchart LR
    Client[Browser / API Client] -->|HTTPS :443| Caddy[Caddy TLS Proxy]
    Caddy -->|Internal HTTP :8000| API[FastAPI + React UI]
    API -->|AST + Read-Only| DB[(SQLite / PostgreSQL / MySQL)]
    API -->|OpenAI API :8001| LLM[vLLM / llama-server]
    API -->|Rotating JSONL + SQLite| Reports[(/app/reports Volume)]
```

- **Edge (`proxy`):** Caddy terminates HTTPS (`tls internal` on `localhost`, automatic Let's Encrypt when `DOMAIN` is set), redirects HTTP `:80` to HTTPS `:443`, enforces security headers (`HSTS`, `CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`), strips `Server`, and limits body size.
- **Application (`api`):** Non-root `appuser`, `read_only: true` root filesystem (`/tmp` tmpfs), `cap_drop: [ALL]`, `no-new-privileges:true`, fail-closed auth (`ENV=production`), `ADMIN_API_KEY` separation, and graceful `SIGTERM` semaphore draining.
- **Inference (`llm-gpu` / `llm-cpu`):** Bound only on the internal Docker network (`llm:8001`); never published to host ports.

---

## 2. Production Quickstart (One Command After Bootstrap)

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
./scripts/bootstrap.sh   # Windows PowerShell: .\scripts\bootstrap.ps1
make prod-up             # Open https://localhost
```

---

## 3. Environment Variable Reference

| Variable | Default (`prod`) | Purpose |
|---|---|---|
| `ENV` | `production` | Enables fail-closed startup validation (`API_KEY` / `ADMIN_API_KEY` >= 32 chars, `DISABLE_AUTH != true`). |
| `DOMAIN` | `localhost` | Public hostname for Caddy TLS (`localhost` uses `tls internal`). |
| `TLS_MODE` | `internal` | Set empty when using a real public `DOMAIN` for Let's Encrypt ACME. |
| `API_KEY` | *(generated)* | Query key sent in `X-API-Key` for `/v1/query`. |
| `ADMIN_API_KEY` | *(generated)* | Privileged key sent in `X-Admin-Key` for `/metrics`, uploads, and deletes. |
| `ALLOW_DB_UPLOAD` | `false` | Disables SQLite file uploads (`403`) and hides UI upload dropzone via `/v1/config`. |
| `MODEL_BACKEND` | `mock` | Set `openai_compat` with `--profile gpu` or `--profile cpu` for real inference. |
| `OPENAI_API_BASE` | `http://llm:8001/v1` | Upstream OpenAI-compatible inference URL. |
| `OPENAI_MODEL` | `default` | Model identifier sent to upstream `vLLM` / `llama-server`. |
| `OPENAI_API_KEY` | *(empty)* | Optional bearer key for upstream LLM server (redacted from logs/errors). |
| `OPENAI_TIMEOUT` | `30.0` | HTTP request timeout in seconds for upstream generation. |
| `T2S_PROD_DB_URL` | *(empty)* | Read-only Postgres/MySQL URL(s) (comma-separated or `alias=url`). Never exposed in API responses. |
| `AUDIT_DB_PATH` | `/app/reports/audit_log.db` | Persistent SQLite audit database path on named volume `t2s_reports`. |
| `AUDIT_JSONL_PATH` | `/app/reports/audit_events.jsonl` | Rotating JSONL audit log (5 MB x 5 backups). |

---

## 4. Backup & Restore of Audit DB

```bash
# Backup audit volume to host
docker run --rm -v fine-tuned-text2sql_t2s_reports:/data -v "$(pwd):/backup" alpine \
  tar czf /backup/audit_backup_$(date +%Y%m%d).tar.gz -C /data .

# Restore audit volume
docker run --rm -v fine-tuned-text2sql_t2s_reports:/data -v "$(pwd):/backup" alpine \
  tar xzf /backup/audit_backup_YYYYMMDD.tar.gz -C /data
```

---

## 5. Upgrade & Smoke Verification

```bash
git pull origin main
docker compose -f docker-compose.prod.yml build api
docker compose -f docker-compose.prod.yml up -d
bash scripts/smoke_prod.sh
```

---

## 6. Troubleshooting

- **`Refusing to start in ENV=production`:** Run `./scripts/bootstrap.sh` or set distinct 32+ character `API_KEY` and `ADMIN_API_KEY` in `.env`.
- **`/ready` returns `503`:** When `MODEL_BACKEND=openai_compat`, verify the `llm` container (`--profile gpu` or `--profile cpu`) is healthy and `/v1/models` returns `200`.
- **`docker` not found on Windows:** Install Docker Desktop or run the local `t2s` CLI (`pip install ".[model]" && t2s doctor && t2s`).

---

## 7. Operations: Backup/Restore, Key Rotation, Preflight, & Upgrades

### Preflight Check (`make doctor`)
```bash
make doctor   # runs `t2s doctor` + `python scripts/ops_doctor.py` (Docker, env vars, DB reachability, model endpoint, disk space)
```

### Backup & Restore (Audit DB + Encrypted Connections)
```bash
# Backup reports/audit_log.db, reports/audit_events.jsonl, reports/connections.json
python scripts/backup_restore.py backup --out-dir reports/backups

# Restore from archive
python scripts/backup_restore.py restore --archive reports/backups/t2s_backup_<TIMESTAMP>.tar.gz --dest .
```

### Rotate `CONNECTION_ENC_KEY`
```bash
python scripts/rotate_connection_key.py --old-key "$OLD_CONNECTION_ENC_KEY"
# Update CONNECTION_ENC_KEY in .env with the printed NEW_CONNECTION_ENC_KEY, then restart:
make prod-down && make prod-up
```

### Upgrade Procedure
1. Back up state: `python scripts/backup_restore.py backup`.
2. Pull new code & rebuild: `git pull && make prod-up`.
3. Verify readiness: `make doctor` and `make prod-test`.
