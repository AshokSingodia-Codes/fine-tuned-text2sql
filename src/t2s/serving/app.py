"""FastAPI Application for Guarded Text-to-SQL Serving."""

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from t2s.config import AppConfig
from t2s.db.resolve import SUPPORTED_SQLITE_EXTENSIONS
from t2s.gen.backends import UpstreamServiceError
from t2s.gen.model_resolver import DEFAULT_GGUF_FILENAME, DEFAULT_HF_REPO_ID, resolve_model_path
from t2s.serving.audit import default_audit_logger
from t2s.serving.auth import (
    is_production_env,
    is_upload_allowed,
    validate_production_security_config,
    verify_admin_key,
    verify_api_key,
)
from t2s.serving.connections import (
    ConnectionConfigError,
    ConnectionManager,
    SSRFProtectionError,
    build_adapter_from_fields,
    get_docker_localhost_hint,
    inspect_account_privileges,
    render_readonly_user_sql,
    scrub_secret,
)
from t2s.serving.explain import (
    check_explain_cost_for_adapter,
    check_explain_cost_for_sqlite,
    compute_answer_trust,
    explain_sql_plain_english,
)
from t2s.serving.metrics import (
    BLOCKED_COUNT,
    LATENCY_HISTOGRAM,
    QUEUE_DEPTH,
    REQUEST_COUNT,
    RETRY_COUNT,
    get_prometheus_metrics,
)
from t2s.serving.ratelimit import RateLimiter, default_daily_quota, default_rate_limiter
from t2s.serving.schemas import (
    ConnectionPayload,
    FeedbackRequest,
    ModelInfoResponse,
    QueryRequest,
    QueryResponse,
    ReadonlySQLRequest,
    ValidateRequest,
    ValidateResponse,
)
from t2s.serving.service import Text2SQLService

app_cfg = AppConfig.load()
serving_cfg = app_cfg.serving
validate_production_security_config()

app = FastAPI(
    title="Guarded Text-to-SQL API",
    description="Serving fine-tuned QLoRA text-to-SQL LLM behind SQL safety guardrails.",
    version="1.0.0",
)

cors_origins_env = os.getenv("CORS_ALLOW_ORIGINS", "*")
cors_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins if cors_origins else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


backend_name = os.getenv("MODEL_BACKEND", "auto")
model_path_env = os.getenv("T2S_MODEL_PATH") or os.getenv("MODEL_PATH")

# DB_DIR: point the server at a directory of SQLite files (local use)
# Fall back cleanly to bundled db/seeds if Spider raw data is absent (fresh clone)
_default_db_dir = (
    "data/raw/spider/database" if Path("data/raw/spider/database").is_dir() else "db/seeds"
)
db_dir = os.getenv("DB_DIR", _default_db_dir)

# HF Space / auto-download support: download GGUF from HF Hub if specified via env
hf_repo = os.getenv("HF_REPO_ID")
gguf_file = os.getenv("GGUF_FILENAME", DEFAULT_GGUF_FILENAME)
if backend_name != "mock" and hf_repo and resolve_model_path(cli_model=model_path_env) is None:
    try:
        from t2s.gen.model_resolver import download_model

        downloaded = download_model(repo_id=hf_repo or DEFAULT_HF_REPO_ID, filename=gguf_file)
        model_path_env = str(downloaded)
    except Exception as e:
        print(f"Warning: Failed to download GGUF from Hugging Face Hub: {e}")

service = Text2SQLService(backend_name=backend_name, model_path=model_path_env, db_base_dir=db_dir)
prod_dbs = service.db_registry.register_prod_adapters_from_env()
connection_manager = ConnectionManager()
for _cid, _cadapter in connection_manager.load_saved_adapters():
    service.db_registry.register_adapter(_cid, _cadapter)
if service.is_mock:
    print("MOCK MODE: SQL is fake, not from the model")
print(f"[startup] backend={backend_name}  db_dir={db_dir}  prod_adapters={len(prod_dbs)}")


def _get_model_mode() -> str:
    """Return 'external' when openai_compat points to a non-loopback endpoint, else 'local'."""
    if os.getenv("MODEL_BACKEND", "auto").strip().lower() != "openai_compat":
        return "local"
    from urllib.parse import urlparse

    raw_base = os.getenv("OPENAI_API_BASE", "http://localhost:8001/v1")
    host = (urlparse(raw_base).hostname or "localhost").lower()
    return "local" if host in ("localhost", "127.0.0.1", "::1", "llm") else "external"


# Concurrency semaphore & bounded queue control
CONCURRENCY_SEMAPHORE = asyncio.Semaphore(serving_cfg.max_concurrent_generations)
CURRENT_QUEUE_WAITERS = 0
ACTIVE_QUERY_TASKS: Dict[str, asyncio.Task[Any]] = {}


@app.on_event("shutdown")
async def graceful_shutdown_drain() -> None:
    """Wait for active generation semaphore slot to drain on SIGTERM before exiting."""
    try:
        await asyncio.wait_for(CONCURRENCY_SEMAPHORE.acquire(), timeout=25.0)
        CONCURRENCY_SEMAPHORE.release()
    except asyncio.TimeoutError:
        pass


@app.middleware("http")
async def payload_size_limit_middleware(request: Request, call_next):
    # Allow up to 50 MB for SQLite file uploads; enforce 64 KB limit on all other endpoints
    limit_bytes = (
        50 * 1024 * 1024
        if request.url.path == "/v1/databases/upload"
        else serving_cfg.max_request_bytes
    )
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > limit_bytes:
        return Response(
            content=json.dumps(
                {"detail": f"Request payload exceeds max limit of {limit_bytes} bytes"}
            ),
            status_code=413,
            media_type="application/json",
        )
    return await call_next(request)


@app.get("/health", tags=["System"])
@app.get("/healthz", tags=["System"])
def health_check() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", tags=["System"])
def readiness_check() -> Dict[str, Any]:
    is_ready = (
        service is not None
        and getattr(service, "backend", None) is not None
        and service.is_upstream_ready()
    )
    if not is_ready:
        raise HTTPException(
            status_code=503,
            detail="Model or upstream LLM service is unavailable. Please retry shortly.",
        )
    return {
        "status": "ready",
        "backend": backend_name,
        "is_mock": service.is_mock,
        "auth_required": is_production_env()
        or os.getenv("DISABLE_AUTH", "false").lower() != "true",
        "model_loaded": True,
        "concurrency_limit": serving_cfg.max_concurrent_generations,
    }


@app.get("/v1/config", tags=["System"])
def get_client_config() -> Dict[str, Any]:
    """Return non-sensitive UI/client feature flags (never exposes keys or DSNs)."""
    return {
        "allow_db_upload": is_upload_allowed(),
        "auth_required": is_production_env()
        or os.getenv("DISABLE_AUTH", "false").lower() != "true",
        "admin_key_required": is_production_env() or bool(os.getenv("ADMIN_API_KEY", "").strip()),
        "writes_enabled": False,
        "is_mock": service.is_mock,
        "model_mode": _get_model_mode(),
        "allow_external_model": os.getenv("ALLOW_EXTERNAL_MODEL", "false").strip().lower()
        == "true",
    }


@app.get("/metrics", tags=["System"])
def metrics(request: Request, admin_role: str = Depends(verify_admin_key)) -> Response:
    profile = os.getenv("APP_PROFILE", "dev").lower()
    if profile == "demo":
        # In demo profile, metrics are disabled to prevent leakage
        raise HTTPException(status_code=403, detail="Metrics endpoint disabled in demo profile")

    if serving_cfg.enable_metrics_auth and not admin_role:
        raise HTTPException(status_code=401, detail="Authentication required for /metrics")

    return Response(content=get_prometheus_metrics(), media_type="text/plain")


@app.get("/v1/databases", tags=["Databases"])
def list_databases() -> Dict[str, Any]:
    dbs = service.db_registry.list_databases()
    return {"total": len(dbs), "databases": dbs}


@app.get("/v1/databases/{db_id}/info", tags=["Databases"])
def get_database_info(db_id: str) -> Dict[str, Any]:
    """Return detailed info for a database: tables + row count per table + size (never DSNs)."""
    import sqlite3 as _sqlite3

    adapter = service.db_registry.get_adapter(db_id)
    if adapter is not None:
        schema = adapter.introspect_schema()
        return {
            "db_id": db_id,
            "dialect": adapter.dialect,
            "table_count": len(schema.tables),
            "tables": [
                {"name": t.name, "row_count": t.row_count if t.row_count is not None else -1}
                for t in schema.tables
            ],
            "size_bytes": 0,
            "size_human": "external",
        }

    db_path = service.db_registry.get_db_path(db_id)
    if not db_path:
        raise HTTPException(status_code=404, detail=f"Database '{db_id}' not found.")
    try:
        conn = _sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables_raw = [r[0] for r in cursor.fetchall() if not r[0].startswith("sqlite_")]
        tables = []
        for tbl in tables_raw:
            try:
                cursor.execute(f'SELECT COUNT(*) FROM "{tbl}"')  # noqa: S608
                row_count = cursor.fetchone()[0]
            except Exception:
                row_count = -1
            tables.append({"name": tbl, "row_count": row_count})
        conn.close()
        size_bytes = db_path.stat().st_size
        return {
            "db_id": db_id,
            "table_count": len(tables),
            "tables": tables,
            "size_bytes": size_bytes,
            "size_human": f"{size_bytes / 1024:.1f} KB"
            if size_bytes < 1_048_576
            else f"{size_bytes / 1_048_576:.1f} MB",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/v1/databases/{db_id}/schema", tags=["Databases"])
def get_database_schema(db_id: str, include_samples: bool = False) -> Dict[str, Any]:
    try:
        ddl = service.db_registry.get_schema_ddl(db_id, include_sample_rows=include_samples)
        return {"db_id": db_id, "schema_ddl": ddl}
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/v1/databases/{db_id}/tree", tags=["Databases"])
def get_database_tree(db_id: str) -> Dict[str, Any]:
    """Return structured table/column schema tree for the Workbench sidebar."""
    import sqlite3 as _sqlite3

    adapter = service.db_registry.get_adapter(db_id)
    if adapter is not None:
        schema = adapter.introspect_schema()
        return {
            "db_id": db_id,
            "dialect": adapter.dialect,
            "tables": [
                {
                    "name": t.name,
                    "row_count": t.row_count if t.row_count is not None else -1,
                    "columns": [
                        {
                            "name": c.name,
                            "type": c.data_type,
                            "primary_key": c.primary_key,
                            "nullable": c.nullable,
                        }
                        for c in t.columns
                    ],
                }
                for t in schema.tables
            ],
        }

    db_path = service.db_registry.get_db_path(db_id)
    if not db_path:
        raise HTTPException(status_code=404, detail=f"Database '{db_id}' not found.")
    conn = _sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        tbl_rows = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        ).fetchall()
        tables = []
        for (tbl_name,) in tbl_rows:
            cols = cur.execute(f"PRAGMA table_info('{tbl_name}');").fetchall()
            try:
                rc = cur.execute(f'SELECT COUNT(*) FROM "{tbl_name}"').fetchone()[0]  # noqa: S608
            except Exception:
                rc = -1
            tables.append(
                {
                    "name": tbl_name,
                    "row_count": rc,
                    "columns": [
                        {
                            "name": c[1],
                            "type": c[2] or "TEXT",
                            "primary_key": bool(c[5]),
                            "nullable": not bool(c[3]),
                        }
                        for c in cols
                    ],
                }
            )
        return {"db_id": db_id, "dialect": "sqlite", "tables": tables}
    finally:
        conn.close()


@app.get("/v1/connections", tags=["Connections"])
def list_connections(_admin: str = Depends(verify_admin_key)) -> Dict[str, Any]:
    """List saved DB connections without returning passwords or DSNs."""
    return {"connections": connection_manager.list_connections()}


connection_test_rate_limiter = RateLimiter(requests_per_minute=10)


@app.post("/v1/connections/test", tags=["Connections"])
def test_connection(
    req: ConnectionPayload,
    request: Request,
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, Any]:
    """Test a DB connection, inspect write privileges, and return a Docker localhost hint if needed."""
    client_ip = request.client.host if request.client else "unknown"
    connection_test_rate_limiter.check_rate_limit(f"conn_test:{client_ip}")
    docker_hint = get_docker_localhost_hint(req.host)
    try:
        adapter = build_adapter_from_fields(
            conn_id=req.name,
            db_type=req.db_type,
            host=req.host,
            port=req.port,
            database=req.database,
            username=req.username,
            password=req.password,
            ssl_mode=req.ssl_mode,
        )
        schema = adapter.introspect_schema()
        can_write, privilege_warning = inspect_account_privileges(adapter)
        return {
            "ok": True,
            "dialect": adapter.dialect,
            "table_count": len(schema.tables),
            "can_write": can_write,
            "privilege_warning": privilege_warning,
            "docker_hint": docker_hint,
        }
    except SSRFProtectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ConnectionConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        safe_err = scrub_secret(str(exc), req.password)
        return {
            "ok": False,
            "dialect": req.db_type,
            "table_count": 0,
            "can_write": False,
            "privilege_warning": None,
            "docker_hint": docker_hint,
            "error": safe_err,
        }


@app.post("/v1/connections", tags=["Connections"])
def create_connection(
    req: ConnectionPayload,
    request: Request,
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, Any]:
    """Validate, encrypt, test, save, and register a new database connection."""
    client_ip = request.client.host if request.client else "unknown"
    connection_test_rate_limiter.check_rate_limit(f"conn_create:{client_ip}")
    docker_hint = get_docker_localhost_hint(req.host)
    try:
        adapter = build_adapter_from_fields(
            conn_id=req.name,
            db_type=req.db_type,
            host=req.host,
            port=req.port,
            database=req.database,
            username=req.username,
            password=req.password,
            ssl_mode=req.ssl_mode,
        )
        schema = adapter.introspect_schema()
        can_write, privilege_warning = inspect_account_privileges(adapter)
        saved = connection_manager.save_connection(
            name=req.name,
            db_type=req.db_type,
            host=req.host,
            port=req.port,
            database=req.database,
            username=req.username,
            password=req.password,
            can_write=can_write,
            privilege_warning=privilege_warning,
            ssl_mode=req.ssl_mode,
        )
        if req.sensitive_columns:
            sens_map = getattr(service, "_sensitive_columns_by_db", {})
            sens_map[saved["id"]] = list(req.sensitive_columns)
            service._sensitive_columns_by_db = sens_map  # type: ignore[attr-defined]
        service.db_registry.register_adapter(saved["id"], adapter)
        return {
            "connection": saved,
            "table_count": len(schema.tables),
            "docker_hint": docker_hint,
        }
    except SSRFProtectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ConnectionConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Connection failed: {scrub_secret(str(exc), req.password)}",
        )


@app.delete("/v1/connections/{conn_id}", tags=["Connections"])
def delete_connection(
    conn_id: str,
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, str]:
    """Delete a saved connection and unregister its adapter."""
    deleted = connection_manager.delete_connection(conn_id)
    service.db_registry.unregister_adapter(conn_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Connection '{conn_id}' not found.")
    return {"status": "deleted", "id": conn_id}


@app.post("/v1/connections/readonly-sql", tags=["Connections"])
def generate_readonly_sql(
    req: ReadonlySQLRequest,
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, str]:
    """Generate CREATE read-only user SQL for the target database."""
    return {"sql": render_readonly_user_sql(req.db_type, req.database)}


@app.get("/v1/connections/{conn_id}/readonly-sql", tags=["Connections"])
def get_connection_readonly_sql(
    conn_id: str,
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, str]:
    """Generate CREATE read-only user SQL for an existing saved connection."""
    conn = connection_manager.get_connection(conn_id)
    if not conn:
        raise HTTPException(status_code=404, detail=f"Connection '{conn_id}' not found.")
    return {"sql": render_readonly_user_sql(conn["db_type"], conn["database"])}


# Upload dir: db/uploads/ is persistent across restarts (unlike /tmp).
# Falls back to /tmp on read-only filesystems (e.g. some HF Spaces).
try:
    _UPLOAD_DIR = Path("db/uploads")
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (_UPLOAD_DIR / ".gitkeep").touch(exist_ok=True)
except OSError:
    _UPLOAD_DIR = Path("/tmp/t2s_uploads")
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Pre-register so previously-uploaded DBs appear immediately on restart
service.db_registry.register_upload_dir(str(_UPLOAD_DIR))


@app.post("/v1/databases/upload", tags=["Databases"])
async def upload_database(
    file: UploadFile = File(...),
    _admin: str = Depends(verify_admin_key),
) -> Dict[str, Any]:
    """Accept a user-provided .sqlite file and register it for querying.

    Constraints enforced:
    - Disabled cleanly (403) when ALLOW_DB_UPLOAD=false
    - File must end in .sqlite, .sqlite3, .db, or .db3
    - File size capped at 50 MB
    - db_id sanitised to alphanumeric + underscore only
    - Runs in the same read-only sandbox as built-in databases
    """
    if not is_upload_allowed():
        raise HTTPException(
            status_code=403, detail="Database uploads are disabled by server policy."
        )
    max_bytes = 50 * 1024 * 1024  # 50 MB
    fname = file.filename or ""
    if not fname.lower().endswith(SUPPORTED_SQLITE_EXTENSIONS):
        exts = ", ".join(SUPPORTED_SQLITE_EXTENSIONS)
        raise HTTPException(status_code=400, detail=f"Only SQLite files ({exts}) are accepted.")

    # Sanitise db_id from filename
    import re

    stem = Path(fname).stem
    db_id_base = re.sub(r"[^a-zA-Z0-9_]", "_", stem)[:60] or "uploaded_db"

    # Auto-rename if db_id already exists (avoid overwriting)
    db_id = db_id_base
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    counter = 1
    while (_UPLOAD_DIR / f"{db_id}.sqlite").exists():
        db_id = f"{db_id_base}_v{counter}"
        counter += 1
        if counter > 99:
            raise HTTPException(
                status_code=409,
                detail=f"Too many versions of '{db_id_base}'. Delete old ones first.",
            )

    dest = (_UPLOAD_DIR / f"{db_id}.sqlite").resolve()

    # Validate SQLite magic bytes before writing
    sqlite_magic = b"SQLite format 3\x00"

    # Stream & size-check
    total = 0
    first_chunk = None
    with open(dest, "wb") as f:
        while chunk := await file.read(65536):
            if first_chunk is None:
                first_chunk = chunk
            total += len(chunk)
            if total > max_bytes:
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="File exceeds 50 MB limit.")
            f.write(chunk)

    # Verify it's a real SQLite file
    if first_chunk is None or not first_chunk[:16].startswith(sqlite_magic[:15]):
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="File is not a valid SQLite3 database.")

    # Register upload dir in registry so the db is immediately queryable
    service.db_registry.register_upload_dir(str(_UPLOAD_DIR))

    info = service.db_registry.get_db_info_from_path(str(dest), db_id)
    return {
        "db_id": db_id,
        "table_count": info.get("table_count", 0),
        "tables": info.get("tables", []),
        "size_bytes": total,
        "renamed": db_id != db_id_base,  # tell client if name was auto-renamed
    }


@app.delete("/v1/databases/{db_id}", tags=["Databases"])
def delete_database(db_id: str, _admin: str = Depends(verify_admin_key)) -> Dict[str, Any]:
    """Delete a user-uploaded database. Built-in Spider databases cannot be deleted."""
    if not is_upload_allowed():
        raise HTTPException(
            status_code=403, detail="Database uploads/deletions are disabled by server policy."
        )
    import re

    if not re.match(r"^[a-zA-Z0-9_]+$", db_id):
        raise HTTPException(status_code=400, detail="Invalid db_id format.")

    # Only allow deleting from the uploads dir — never spider databases
    candidate = (_UPLOAD_DIR / f"{db_id}.sqlite").resolve()
    if not candidate.exists() or _UPLOAD_DIR.resolve() not in candidate.parents:
        raise HTTPException(
            status_code=404,
            detail=f"'{db_id}' not found in uploads or is a built-in database (cannot delete).",
        )

    candidate.unlink()
    return {"deleted": db_id, "status": "ok"}


@app.post("/v1/query/{client_request_id}/cancel", tags=["Inference"])
async def cancel_query(
    client_request_id: str,
    _api_key: str = Depends(verify_api_key),
) -> Dict[str, Any]:
    """Cancel an in-flight /v1/query execution by client_request_id."""
    task = ACTIVE_QUERY_TASKS.get(client_request_id)
    if task is not None and not task.done():
        task.cancel()
        return {"status": "cancelling", "client_request_id": client_request_id}
    return {"status": "not_found_or_done", "client_request_id": client_request_id}


@app.post("/v1/query", response_model=QueryResponse, tags=["Inference"])
async def query_text2sql(
    req: QueryRequest,
    request: Request,
    api_key: str = Depends(verify_api_key),
) -> QueryResponse:
    global CURRENT_QUEUE_WAITERS

    # 1. Global / per-user rate limit check (returns 429)
    # Note on Proxies: If behind a reverse proxy without trusted proxy headers, client IP may be proxy IP.
    # We prioritize API key, then leftmost X-Forwarded-For IP, falling back to direct client host or 'global'.
    client_ip = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        client_ip = forwarded.split(",")[0].strip()
    rate_limit_key = api_key or client_ip or "global"
    default_rate_limiter.check_rate_limit(rate_limit_key)
    default_daily_quota.check_and_increment(rate_limit_key)

    # 2. Check request queue depth limit (reject with 503 if overloaded)
    if CURRENT_QUEUE_WAITERS >= serving_cfg.max_queue_depth:
        REQUEST_COUNT.labels(endpoint="/v1/query", status="overloaded_503").inc()
        raise HTTPException(
            status_code=503,
            detail="Server is at peak capacity. Concurrency queue full, please retry shortly.",
        )

    CURRENT_QUEUE_WAITERS += 1
    QUEUE_DEPTH.set(CURRENT_QUEUE_WAITERS)

    try:
        # Acquire concurrency semaphore with timeout
        async with CONCURRENCY_SEMAPHORE:
            CURRENT_QUEUE_WAITERS -= 1
            QUEUE_DEPTH.set(CURRENT_QUEUE_WAITERS)

            # Enforce max execution timeout (default 30.0s) and track task for cancel
            cid = (req.client_request_id or "").strip()
            query_task = asyncio.create_task(
                asyncio.to_thread(
                    service.process_query,
                    db_id=req.db_id,
                    question=req.question,
                    include_sample_rows=req.include_sample_rows,
                    enable_consensus=req.enable_consensus,
                    n_samples=min(req.n_samples, 5),
                )
            )
            if cid:
                ACTIVE_QUERY_TASKS[cid] = query_task
            try:
                res = await asyncio.wait_for(
                    query_task,
                    timeout=serving_cfg.request_timeout_seconds,
                )
            except asyncio.CancelledError:
                raise HTTPException(status_code=499, detail="Query cancelled by user.")
            except asyncio.TimeoutError:
                query_task.cancel()
                REQUEST_COUNT.labels(endpoint="/v1/query", status="timeout_504").inc()
                raise HTTPException(
                    status_code=504,
                    detail=f"Query generation timed out after {serving_cfg.request_timeout_seconds} seconds",
                )
            finally:
                if cid:
                    ACTIVE_QUERY_TASKS.pop(cid, None)

        total_sec = res["timings_ms"].get("total_ms", 0.0) / 1000.0
        LATENCY_HISTOGRAM.labels(stage="total").observe(total_sec)

        status_label = "success" if res["allowed"] else "blocked"
        REQUEST_COUNT.labels(endpoint="/v1/query", status=status_label).inc()

        if not res["allowed"]:
            # Sanitized reason classification (no internal policy rule leaking)
            reason_cat = res["reasons"][0][:50] if res["reasons"] else "unknown"
            BLOCKED_COUNT.labels(reason_category=reason_cat).inc()

        if res.get("retried"):
            RETRY_COUNT.inc()

        default_audit_logger.log_query(
            request_id=res["request_id"],
            api_key=api_key or "anonymous",
            db_id=res["db_id"],
            question=res["question"],
            generated_sql=res["sql"],
            allowed=res["allowed"],
            reasons=res["reasons"],
            row_count=res["row_count"],
            retried=res["retried"],
            execution_time_ms=res["timings_ms"].get("total_ms", 0.0),
        )

        # Enforce max result bytes cap (default 512 KB)
        max_result_bytes = int(os.getenv("MAX_RESULT_BYTES", str(512 * 1024)))
        if res.get("rows"):
            kept_rows = []
            acc_bytes = 2
            for row in res["rows"]:
                r_bytes = len(json.dumps(row, default=str).encode("utf-8")) + 1
                if acc_bytes + r_bytes > max_result_bytes and kept_rows:
                    res["truncated"] = True
                    break
                kept_rows.append(row)
                acc_bytes += r_bytes
            res["rows"] = kept_rows
            res["row_count"] = len(kept_rows)

        res["model_mode"] = _get_model_mode()
        res["row_cap_hit"] = bool(
            res.get("truncated") or res.get("row_count", 0) >= service.policy.max_row_limit
        )
        if res.get("allowed") and res.get("sql"):
            dialect_str = res.get("dialect", "sqlite")
            res["explanation"] = explain_sql_plain_english(res["sql"], dialect=dialect_str)
            trust = compute_answer_trust(
                question=res["question"],
                sql=res["sql"],
                dialect=dialect_str,
                retried=bool(res.get("retried")),
                consensus_score=res.get("consensus_score"),
            )
            res.update(trust)
            adapter_obj = service.db_registry.get_adapter(req.db_id)
            if adapter_obj is not None:
                res["explain_warning"] = check_explain_cost_for_adapter(adapter_obj, res["sql"])
            else:
                db_p = service.db_registry.get_db_path(req.db_id)
                if db_p is not None:
                    res["explain_warning"] = check_explain_cost_for_sqlite(db_p, res["sql"])

        return QueryResponse(**res)
    except UpstreamServiceError as exc:
        REQUEST_COUNT.labels(endpoint="/v1/query", status="upstream_503").inc()
        raise HTTPException(status_code=503, detail=str(exc))
    except HTTPException:
        raise
    except Exception as e:
        REQUEST_COUNT.labels(endpoint="/v1/query", status="error").inc()
        raise HTTPException(status_code=500, detail=f"Query processing failed: {e}")
    finally:
        QUEUE_DEPTH.set(CURRENT_QUEUE_WAITERS)


@app.post("/v1/sql/validate", response_model=ValidateResponse, tags=["Safety"])
def validate_sql(req: ValidateRequest) -> ValidateResponse:
    verdict = service.validator.validate(req.sql)
    return ValidateResponse(
        allowed=verdict.allowed,
        reasons=verdict.reasons,
        rewritten_sql=verdict.rewritten_sql,
    )


@app.post("/v1/feedback", tags=["Feedback"])
def submit_feedback(req: FeedbackRequest) -> Dict[str, str]:
    default_audit_logger.log_feedback(
        request_id=req.request_id,
        rating=req.rating,
        comment=req.comment,
    )
    return {"status": "feedback_recorded"}


@app.get("/v1/model/info", response_model=ModelInfoResponse, tags=["Model Info"])
def get_model_info() -> ModelInfoResponse:
    metrics_path = Path("results/eval_spider_latest.json")
    headline = {}
    if metrics_path.exists():
        with open(metrics_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Expose Config D (or C) authoritative verified numbers
            headline = data.get("configs", {}).get("D", {})
    elif Path("reports/metrics_finetuned_C.json").exists():
        with open("reports/metrics_finetuned_C.json", "r", encoding="utf-8") as f:
            headline = json.load(f)

    return ModelInfoResponse(
        model_name="Qwen2.5-Coder-3B-Instruct",
        version="1.0-QLoRA",
        quantization="GGUF Q4_K_M",
        headline_metrics=headline,
    )


# Serve built React frontend if dist directory exists (single-container deployment)
frontend_dist = Path("frontend/dist")
if frontend_dist.exists() and (frontend_dist / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
else:
    from fastapi.responses import HTMLResponse

    @app.get("/", include_in_schema=False)
    def root_landing() -> HTMLResponse:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;max-width:640px;margin:48px auto;line-height:1.6'>"
            "<h2>Guarded Text-to-SQL API is running</h2>"
            "<p>Open <a href='/docs'>/docs</a> for the interactive API explorer, or build the React Web UI with:</p>"
            "<pre>cd frontend && npm install && npm run build && cd ..</pre>"
            "</body></html>"
        )
