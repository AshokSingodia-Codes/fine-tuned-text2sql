"""PostgreSQL and MySQL DatabaseAdapters built on SQLAlchemy Core with read-only enforcement."""

import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from t2s.db.adapters.base import (
    ColumnSchema,
    DatabaseAdapter,
    ForeignKeySchema,
    SchemaModel,
    TableSchemaModel,
    WriteSession,
)
from t2s.db.pruning import DEFAULT_SCHEMA_TOKEN_BUDGET, estimate_tokens, prune_schema_ddl
from t2s.safety.executor import ExecutionResult


def scrub_dsn_credentials(text: str) -> str:
    """Remove embedded user:password@ credentials from URLs or driver error messages."""
    if not text:
        return text
    scrubbed = re.sub(r"(://[^:/@\s]+):([^/@\s]+)@", r"\1:[REDACTED]@", text)
    return re.sub(r"(password\s*=\s*)([^\s,;]+)", r"\1[REDACTED]", scrubbed, flags=re.IGNORECASE)


def _build_sqlalchemy_url(raw_url: str, password: Optional[str] = None) -> Tuple[str, str]:
    """Normalize postgresql:// or mysql:// URL to SQLAlchemy driver URL without mutating secrets."""
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme in ("postgresql", "postgres", "postgresql+psycopg", "postgresql+psycopg2"):
        dialect = "postgres"
        sa_scheme = "postgresql+psycopg"
    elif scheme in ("mysql", "mysql+pymysql"):
        dialect = "mysql"
        sa_scheme = "mysql+pymysql"
    else:
        raise ValueError(f"Unsupported database URL scheme '{parsed.scheme}'.")

    user = parsed.username or ""
    pw = password if password is not None else (parsed.password or "")
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    if user and pw:
        netloc = f"{user}:{pw}@{host}{port}"
    elif user:
        netloc = f"{user}@{host}{port}"
    else:
        netloc = f"{host}{port}"
    sa_url = urlunparse(parsed._replace(scheme=sa_scheme, netloc=netloc))
    return dialect, sa_url


def _require_sqlalchemy_and_driver(dialect: str) -> Any:
    try:
        import sqlalchemy
    except ImportError as exc:
        extra = "postgres" if dialect == "postgres" else "mysql"
        raise ImportError(
            f"SQLAlchemy and the {dialect} driver are required. Install with:\n"
            f'  pip install ".[{extra}]"'
        ) from exc

    if dialect == "postgres":
        try:
            import psycopg  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                'PostgreSQL driver (psycopg) is not installed. Install with: pip install ".[postgres]"'
            ) from exc
    elif dialect == "mysql":
        try:
            import pymysql  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                'MySQL driver (pymysql) is not installed. Install with: pip install ".[mysql]"'
            ) from exc
    return sqlalchemy


class SQLAlchemyWriteSession(WriteSession):
    """Transactional read-write session backed by SQLAlchemy Connection + Transaction."""

    def __init__(self, engine: Any, dialect: str) -> None:
        from sqlalchemy import text

        self._text = text
        self.dialect = dialect
        self.conn = engine.connect()
        if getattr(engine.dialect, "name", "") == "sqlite":
            self.conn.execute(text("PRAGMA query_only = OFF;"))
            self.conn.execute(text("PRAGMA foreign_keys = ON;"))
            if self.conn.in_transaction():
                self.conn.commit()
        self.tx = self.conn.begin()

    def execute(self, sql: str, params: Any = ()) -> Tuple[int, List[Dict[str, Any]], Any]:
        if isinstance(params, dict):
            bound: Any = params
        elif isinstance(params, (list, tuple)) and "?" in sql:
            # Fallback if positional qmark params are passed directly
            converted = sql
            mapped: Dict[str, Any] = {}
            for idx, val in enumerate(params):
                key = f"_arg{idx}"
                converted = converted.replace("?", f":{key}", 1)
                mapped[key] = val
            res = self.conn.execute(self._text(converted), mapped)
            affected = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 1
            last_id = getattr(res, "lastrowid", None)
            return affected, [], last_id
        else:
            bound = {}
        res = self.conn.execute(self._text(sql), bound)
        affected = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 1
        last_id = getattr(res, "lastrowid", None)
        return affected, [], last_id

    def query_dicts(self, sql: str, params: Any = ()) -> List[Dict[str, Any]]:
        if isinstance(params, dict):
            bound: Any = params
        elif isinstance(params, (list, tuple)) and "?" in sql:
            converted = sql
            mapped: Dict[str, Any] = {}
            for idx, val in enumerate(params):
                key = f"_arg{idx}"
                converted = converted.replace("?", f":{key}", 1)
                mapped[key] = val
            res = self.conn.execute(self._text(converted), mapped)
            return [dict(row._mapping) for row in res.fetchall()]
        else:
            bound = {}
        res = self.conn.execute(self._text(sql), bound)
        return [dict(row._mapping) for row in res.fetchall()]

    def commit(self) -> None:
        self.tx.commit()

    def rollback(self) -> None:
        self.tx.rollback()

    def close(self) -> None:
        self.conn.close()


class SQLAlchemyAdapter(DatabaseAdapter):
    """Shared SQLAlchemy adapter implementing read-only + transactional write for Postgres & MySQL."""

    def __init__(
        self,
        url: str,
        password: Optional[str] = None,
        db_id: Optional[str] = None,
        engine: Any = None,
        ssl_mode: Optional[str] = None,
        host_validator: Optional[Any] = None,
    ) -> None:
        dialect, sa_url = _build_sqlalchemy_url(url, password=password)
        self._dialect = dialect
        parsed = urlparse(url)
        self._db_id = db_id or parsed.path.lstrip("/") or dialect

        if engine is not None:
            self.engine = engine
        else:
            sa = _require_sqlalchemy_and_driver(dialect)
            connect_args: Dict[str, Any] = {}
            norm_ssl = (ssl_mode or "").strip().lower()
            if norm_ssl in ("require", "verify-ca", "verify-full"):
                if dialect == "postgres":
                    connect_args["sslmode"] = norm_ssl
                elif dialect == "mysql":
                    connect_args["ssl"] = {"check_hostname": norm_ssl == "verify-full"}
            self.engine = sa.create_engine(
                sa_url,
                pool_pre_ping=True,
                pool_size=5,
                max_overflow=5,
                pool_timeout=10,
                pool_recycle=1800,
                connect_args=connect_args,
                future=True,
            )
            if host_validator is not None:

                @sa.event.listens_for(self.engine, "do_connect")
                def _validate_before_connect(
                    _dialect: Any, _conn_rec: Any, _cargs: Any, _cparams: Any
                ) -> None:
                    host_validator()

    @property
    def dialect(self) -> str:
        return self._dialect

    @property
    def db_id(self) -> str:
        return self._db_id

    def get_engine(self) -> Any:
        """Return the underlying SQLAlchemy Engine instance."""
        return self.engine

    def introspect_schema(self) -> SchemaModel:
        from sqlalchemy import inspect, text

        inspector = inspect(self.engine)
        table_names = sorted(inspector.get_table_names())
        tables: List[TableSchemaModel] = []

        with self.engine.connect() as conn:
            for tbl in table_names:
                pk_info = inspector.get_pk_constraint(tbl) or {}
                pk_cols = set(pk_info.get("constrained_columns") or [])
                cols: List[ColumnSchema] = []
                for c in inspector.get_columns(tbl):
                    cols.append(
                        ColumnSchema(
                            name=c["name"],
                            data_type=str(c["type"]).upper(),
                            nullable=bool(c.get("nullable", True)),
                            primary_key=c["name"] in pk_cols,
                            default_value=c.get("default"),
                        )
                    )
                fks: List[ForeignKeySchema] = []
                for fk in inspector.get_foreign_keys(tbl):
                    con = fk.get("constrained_columns") or []
                    ref_tbl = fk.get("referred_table")
                    ref_cols = fk.get("referred_columns") or []
                    for fc, rc in zip(con, ref_cols):
                        if ref_tbl:
                            fks.append(
                                ForeignKeySchema(column=fc, ref_table=ref_tbl, ref_column=rc)
                            )

                unique_cols: List[str] = []
                for uc in inspector.get_unique_constraints(tbl):
                    ucols = uc.get("column_names") or []
                    if len(ucols) == 1:
                        unique_cols.append(ucols[0])

                row_count = None
                try:
                    q_tbl = f"`{tbl}`" if self._dialect == "mysql" else f'"{tbl}"'
                    row_count = int(
                        conn.execute(text(f"SELECT COUNT(*) FROM {q_tbl}")).scalar_one()
                    )
                except Exception:
                    pass

                tables.append(
                    TableSchemaModel(
                        name=tbl,
                        columns=cols,
                        foreign_keys=fks,
                        unique_columns=unique_cols,
                        row_count=row_count,
                    )
                )

        return SchemaModel(tables=tables, dialect=self._dialect)

    def render_sqlite_ddl(self, question: Optional[str] = None) -> Tuple[str, List[str]]:
        schema_model = self.introspect_schema()
        full_ddl = schema_model.to_sqlite_ddl()
        if not question or estimate_tokens(full_ddl) <= DEFAULT_SCHEMA_TOKEN_BUDGET:
            return full_ddl, []
        return prune_schema_ddl(schema_model, question=question)

    def execute_read(
        self,
        sql: str,
        timeout_seconds: float = 3.0,
        max_rows: int = 100,
    ) -> ExecutionResult:
        from sqlalchemy import text

        start = time.perf_counter()
        timeout_ms = max(100, int(timeout_seconds * 1000))

        try:
            with self.engine.connect() as conn:
                sa_engine_dialect = getattr(self.engine.dialect, "name", "")
                if sa_engine_dialect == "sqlite":
                    conn.execute(text("PRAGMA query_only = ON"))
                    if conn.in_transaction():
                        conn.commit()
                elif self._dialect == "mysql":
                    conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
                    try:
                        conn.execute(text(f"SET SESSION MAX_EXECUTION_TIME = {timeout_ms}"))
                    except Exception:
                        pass
                    if conn.in_transaction():
                        conn.commit()
                tx = conn.begin()
                try:
                    if sa_engine_dialect != "sqlite" and self._dialect == "postgres":
                        conn.execute(text("SET TRANSACTION READ ONLY"))
                        conn.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
                    res = conn.execute(text(sql))
                    columns = list(res.keys()) if res.returns_rows else []
                    fetched = res.fetchmany(max_rows + 1) if res.returns_rows else []
                    truncated = len(fetched) > max_rows
                    rows = [tuple(r) for r in (fetched[:max_rows] if truncated else fetched)]
                    tx.rollback()
                    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
                    return ExecutionResult(
                        success=True,
                        columns=columns,
                        rows=rows,
                        row_count=len(rows),
                        execution_time_ms=elapsed_ms,
                        truncated=truncated,
                        error=None,
                    )
                except Exception as exc:
                    tx.rollback()
                    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
                    return ExecutionResult(
                        success=False,
                        execution_time_ms=elapsed_ms,
                        error=f"{self._dialect} read-only execution error: {scrub_dsn_credentials(str(exc))}",
                    )
                finally:
                    if sa_engine_dialect == "sqlite":
                        try:
                            conn.execute(text("PRAGMA query_only = OFF"))
                        except Exception:
                            pass
                    elif self._dialect == "mysql":
                        try:
                            conn.execute(text("SET SESSION TRANSACTION READ WRITE"))
                        except Exception:
                            pass
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return ExecutionResult(
                success=False,
                execution_time_ms=elapsed_ms,
                error=f"{self._dialect} connection error: {scrub_dsn_credentials(str(exc))}",
            )

    def begin_write(self) -> WriteSession:
        return SQLAlchemyWriteSession(self.engine, dialect=self._dialect)


class PostgresAdapter(SQLAlchemyAdapter):
    """PostgreSQL adapter using SQLAlchemy Core + psycopg."""

    def __init__(
        self,
        url: str,
        password: Optional[str] = None,
        db_id: Optional[str] = None,
        engine: Any = None,
        ssl_mode: Optional[str] = None,
        host_validator: Optional[Any] = None,
    ) -> None:
        super().__init__(
            url=url,
            password=password,
            db_id=db_id,
            engine=engine,
            ssl_mode=ssl_mode,
            host_validator=host_validator,
        )


class MySQLAdapter(SQLAlchemyAdapter):
    """MySQL adapter using SQLAlchemy Core + pymysql."""

    def __init__(
        self,
        url: str,
        password: Optional[str] = None,
        db_id: Optional[str] = None,
        engine: Any = None,
        ssl_mode: Optional[str] = None,
        host_validator: Optional[Any] = None,
    ) -> None:
        super().__init__(
            url=url,
            password=password,
            db_id=db_id,
            engine=engine,
            ssl_mode=ssl_mode,
            host_validator=host_validator,
        )
