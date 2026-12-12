# User Manual (Non-Technical Guide)

Ask questions about your database in plain English—no SQL knowledge required. This guide walks you through setup, connecting a database, reading results safely, and fixing common issues.

---

## 1. Install Prerequisites

Before starting, make sure your computer has the required software installed. See the **[Prerequisites section in README.md](../README.md#part-2-prerequisites)** for exact minimum versions, disk space, and Windows WSL2 notes.

---

## 2. Get the Code and Start the App

Open a terminal (**Git Bash** or **WSL** on Windows; **Terminal** on macOS/Linux) and run:

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
./scripts/bootstrap.sh      # On Windows PowerShell: .\scripts\bootstrap.ps1
make prod-up                # Or: docker compose -f docker-compose.prod.yml up -d
```

- **Where to open the app:** Open **https://localhost** in your browser. (Because it uses a self-signed local TLS certificate, click *Advanced -> Proceed to localhost* the first time.)
- **Where to find your generated keys:** `bootstrap.sh` creates a `.env` file in the project folder containing `API_KEY` (for asking questions) and `ADMIN_API_KEY` (for adding/removing database connections and viewing metrics).
- **First start time:** Building containers the first time takes ~2–4 minutes. Subsequent starts take ~15–30 seconds.
- **Instant demo mode (with sample SQLite, PostgreSQL, and MySQL databases preloaded):** Run `make demo` instead of `make prod-up`.

---

## 3. Unlock the App

When you open the Workbench, click **Unlock** (or the key icon) and paste your `API_KEY` (and `ADMIN_API_KEY` if you plan to add database connections) from `.env`.

- **Session lifetime:** Keys are held in browser memory / `sessionStorage` for **30 minutes**—never in `localStorage` or baked into the frontend bundle.
- **Locking:** Click **Lock** in the top bar at any time to clear your keys immediately.

---

## 4. Connect a Database

Click **+ Connect Database** in the top-left of the Workbench.

![Connect Database Modal](screenshots/workbench_connect_modal.png)

Choose one of three ways to connect:

1. **PostgreSQL or MySQL / MariaDB:**
   - Enter **Host**, **Port** (`5432` for Postgres, `3306` for MySQL), **Database**, **Username**, and **Password**.
   - **Connecting to a database on your own PC while running in Docker:** Use `host.docker.internal` instead of `localhost` or `127.0.0.1`.
   - **TLS:** Choose `sslmode=require` or `verify-full` (PostgreSQL) or enable SSL (MySQL) when connecting over a network.
   - Click **Test Connection** before saving.
2. **SQLite file:** Upload a `.sqlite` / `.db` file (when `ALLOW_DB_UPLOAD=true`) or select a bundled sample database like `chinook`.

### Read-Only Privilege Warning

If the database account you entered has permission to modify data (`INSERT`, `UPDATE`, `DELETE`, `DROP`), the Workbench shows a warning banner:

![Write Privilege Warning](screenshots/workbench_pg_warning.png)

Click **Generate Read-Only SQL** to copy the exact `CREATE USER` / `GRANT SELECT` commands (from `deploy/sql/`) for your database administrator to run.

---

## 5. Explore the Schema Tree

Once connected, the **left sidebar** shows all databases, tables, and column names with their data types (e.g., `TEXT`, `INTEGER`, `TIMESTAMP`). Click a table to expand its columns so you can see what fields are available to ask about.

---

## 6. How to Ask Questions in Plain English

Type your question into the center box and press **Ask** (or `Enter`).

**Tips for better answers:**
- Mention the **metric** and **grouping** clearly: *"Show total sales by country, sorted highest first."*
- Include **time ranges** explicitly: *"How many orders were placed in 2024?"*
- Avoid vague pronouns when switching topics; start a fresh question if you change tables.

---

## 7. Reading Your Answer

![Workbench Results View](screenshots/workbench_results.png)

Every answer includes:

- **Results Grid:** Sortable columns, pagination, and a **Download CSV** button.
- **Row-Limit Notice:** Queries are automatically capped at **`LIMIT 100`** rows. If 100 rows are returned, a notice reminds you that more rows may exist in the database.
- **Generated SQL Panel:** Read-only view of the exact SQL that ran, with a **Copy SQL** button.
- **Plain-English Explanation & Tables Used:** Summarizes which tables, joins, and filters were used.
- **Low-Confidence Cue:** Highlighted automatically if the validator repaired the SQL or if consensus votes disagreed.
- **Heavy-Query Warning:** An `EXPLAIN`-based cost guard warns you before running expensive full-table scans.
- **Cancel Button:** Stops an in-flight query if it is taking too long.
- **History & Feedback:** Re-run past questions from the history list or click **Thumbs Down** to log a bad answer locally.

---

## 8. Blocked Queries (Safety Guardrails)

The HTTP API is strictly **read-only**. If you—or a prompt-injection attempt—ask to delete, update, insert, or drop data, or query admin-tagged sensitive columns (`password`, `ssn`, `token`), the AST validator blocks it before it ever reaches your database:

![Blocked Query Example](screenshots/workbench_blocked.png)

Example block message:
> `Blocked: Only read-only SELECT statements are permitted. Destructive or schema-modifying operations (DROP) are forbidden.`

---

## 9. Privacy & Model Badge

Look at the badge in the top bar:
- **Local Model** (`llama_cpp`): All inference runs on your own machine; no data leaves your network.
- **External Model** (`openai_compat`): Disabled by default; only active if `ALLOW_EXTERNAL_MODEL=true` is explicitly set.

**What is sent to the model:** Only your question and the database **schema** (table and column names). Table rows are **never** sent to the model (unless you explicitly enable `--include-samples` for low-cardinality CLI evaluation with a local model).

---

## 10. Stop, Restart, Backup, Upgrade & Doctor

```bash
# Stop the stack
make prod-down

# Restart
make prod-up

# Check Docker, env vars, DB reachability, model endpoint, and disk space
make doctor

# Backup / restore audit DB and encrypted connection store
python scripts/backup_restore.py backup --out backups/
python scripts/backup_restore.py restore --in backups/<archive>.tar.gz

# Upgrade to latest release
git pull && make prod-up
```

---

## 11. Troubleshooting

| Problem | Likely Cause | Fix |
|---|---|---|
| **Browser shows security warning on `https://localhost`** | Self-signed local Caddy TLS certificate | Click *Advanced -> Proceed to localhost* (expected for local TLS). |
| **401 Unauthorized** | Missing or wrong `API_KEY` | Click **Unlock** and paste `API_KEY` from `.env`. |
| **403 Forbidden on `/metrics` or Connections** | `ADMIN_API_KEY` required | Unlock with `ADMIN_API_KEY` from `.env`, or check `ALLOW_DB_UPLOAD=true`. |
| **Cannot reach DB on `localhost` from Docker** | Container `localhost` is the container itself | Use `host.docker.internal` as the DB host in the Connect modal. |
| **First request takes ~30–60s on CPU** | GGUF model loads lazily on first query | Wait for the first query; subsequent queries run faster (`p50 = 4.68 s` in benchmark). |
| **Answers say `SELECT 1;` (Mock Mode)** | No `.gguf` model file in `models/` | Download `Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf` into `models/` and set `MODEL_BACKEND=llama_cpp`. |
| **DB connection rejected by SSRF guard** | Link-local (`169.254.x.x`) or public IP blocked by default | Use a private/loopback host or set `ALLOW_PUBLIC_DB_HOSTS=true` / `DB_HOST_ALLOWLIST`. |
| **Upload zone is hidden in UI** | `ALLOW_DB_UPLOAD=false` (production default) | Set `ALLOW_DB_UPLOAD=true` in `.env` if you want browser SQLite uploads. |
| **Session locked after 30 minutes** | Automatic 30-min `sessionStorage` timeout | Re-enter your key in the **Unlock** dialog. |
| **`Port 80/443 already in use`** | Another web server is running on 80/443 | Stop the conflicting service or remap ports in `docker-compose.prod.yml`. |

---

## 12. Honest Limits (What This Tool Cannot Do)

- **It can make mistakes:** The local 3B model gets ~70.7% accuracy on Spider dev (`n = 1,034`) and 77.5% on Chinook (`n = 40`). Always verify important numbers in the **Generated SQL** panel.
- **Read-only via the web UI:** You cannot insert, update, or delete rows through the Workbench or HTTP API.
- **100-row cap:** Every query is capped at 100 rows.
- **Non-commercial default weights:** The bundled `Qwen2.5-Coder-3B-Instruct` GGUF is under the **Qwen Research License** (non-commercial). For commercial use, point `MODEL_BACKEND=openai_compat` to an Apache-2.0/MIT model (see `docs/COMMERCIAL_MODEL_RUNBOOK.md`).
