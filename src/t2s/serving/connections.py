"""Secure connection manager: Fernet encryption at rest, SSRF protection, and privilege checks."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from cryptography.fernet import Fernet, InvalidToken

from t2s.db.adapters.base import DatabaseAdapter
from t2s.db.adapters.sqlalchemy_adapter import (
    MySQLAdapter,
    PostgresAdapter,
    scrub_dsn_credentials,
)
from t2s.db.adapters.sqlite_adapter import SQLiteAdapter
from t2s.db.resolve import resolve_database
from t2s.serving.auth import is_production_env

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class SSRFProtectionError(ValueError):
    """Raised when a target database host is blocked by SSRF or allowlist policy."""


class ConnectionConfigError(ValueError):
    """Raised when connection configuration or encryption key setup is invalid."""


def _is_running_in_docker() -> bool:
    return Path("/.dockerenv").exists() or os.getenv("RUNNING_IN_DOCKER", "").lower() == "true"


def get_docker_localhost_hint(host: str) -> Optional[str]:
    """Return a helpful Docker hint when connecting to localhost from inside a container."""
    if host.strip().lower() in _LOOPBACK_HOSTS and _is_running_in_docker():
        return (
            "The app is running inside a Docker container. Use 'host.docker.internal' "
            "instead of 'localhost' or '127.0.0.1' to reach a database on your host machine."
        )
    return None


def scrub_secret(text: str, secret: Optional[str] = None) -> str:
    """Scrub DSN credentials and any explicit secret value from error/log strings."""
    cleaned = scrub_dsn_credentials(text or "")
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def _ip_allowed_by_ssrf_policy(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allow_public: bool,
) -> Tuple[bool, str]:
    """Check a single IP (unwrapping IPv4-mapped IPv6) against SSRF policy."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local:
        return False, f"Link-local / cloud metadata IP '{ip}' is blocked by SSRF policy."
    if ip.is_multicast or ip.is_unspecified:
        return False, f"Non-unicast or unspecified IP '{ip}' is blocked by SSRF policy."
    if not allow_public and not (ip.is_private or ip.is_loopback):
        return (
            False,
            f"Public host IP '{ip}' is blocked by default. Set ALLOW_PUBLIC_DB_HOSTS=true to allow external database hosts.",
        )
    return True, ""


def _parse_numeric_or_literal_ip(
    host: str,
) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse standard, IPv4-mapped IPv6, decimal, hex, or octal IPv4 host representations."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # Single integer form (decimal e.g. 2852039166, hex e.g. 0xa9fea9fe, octal e.g. 025177524776)
    if re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|0[0-7]+|[0-9]+)", host):
        try:
            val = int(host, 0)
            if 0 <= val <= 0xFFFFFFFF:
                return ipaddress.IPv4Address(val)
        except ValueError:
            pass
    # Dotted hex/octal segments (e.g. 0x7f.0.0.1, 0251.0376.0251.0376)
    if "." in host and all(
        re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|[0-9]+)", p) for p in host.split(".")
    ):
        parts = host.split(".")
        if len(parts) == 4:
            try:
                octets: List[int] = []
                for p in parts:
                    v = (
                        int(p, 16)
                        if p.lower().startswith("0x")
                        else int(p, 8 if p.startswith("0") and len(p) > 1 else 10)
                    )
                    if not (0 <= v <= 255):
                        raise ValueError("octet out of range")
                    octets.append(v)
                return ipaddress.IPv4Address(".".join(str(o) for o in octets))
            except ValueError:
                pass
    return None


def _matches_allowlist(
    host: str,
    resolved_ips: List[ipaddress.IPv4Address | ipaddress.IPv6Address],
    allowlist_entries: List[str],
) -> bool:
    """Return True if hostname or any resolved IP matches DB_HOST_ALLOWLIST."""
    host_low = host.strip().lower()
    for entry in allowlist_entries:
        e_low = entry.strip().lower()
        if not e_low:
            continue
        if host_low == e_low:
            return True
        try:
            net = ipaddress.ip_network(e_low, strict=False)
            if any(ip in net for ip in resolved_ips):
                return True
        except ValueError:
            continue
    return False


def validate_connection_inputs(
    db_type: str,
    host: str,
    port: Optional[int],
    database: str,
    ssl_mode: str = "",
) -> None:
    """Validate host, port, database name, and ssl_mode before building DSN."""
    kind = db_type.strip().lower()
    if kind not in ("sqlite", "postgres", "postgresql", "mysql", "mariadb"):
        raise ConnectionConfigError(
            f"Unsupported database type '{db_type}'. Use sqlite, postgres, or mysql."
        )
    if not database or not database.strip():
        raise ConnectionConfigError("Database name or path is required.")
    if kind != "sqlite":
        if len(database.strip()) > 128 or any(
            c in database for c in (";", "?", "&", "\n", "\r", "\x00")
        ):
            raise ConnectionConfigError("Invalid database name characters or length.")
        h = (host or "").strip()
        if (
            not h
            or len(h) > 253
            or any(c in h for c in ("@", "://", "/", "?", "#", ";", " ", "\n", "\r", "\x00"))
        ):
            raise SSRFProtectionError("Invalid database host format.")
        if port is not None and not (1 <= int(port) <= 65535):
            raise ConnectionConfigError("Port must be between 1 and 65535.")
        norm_ssl = (ssl_mode or "").strip().lower()
        if norm_ssl and norm_ssl not in ("require", "verify-ca", "verify-full"):
            raise ConnectionConfigError(
                "ssl_mode must be empty, 'require', 'verify-ca', or 'verify-full'."
            )


def validate_db_host(host: str) -> List[str]:
    """Validate database host against SSRF rules, metadata IPs, and optional DB_HOST_ALLOWLIST."""
    cleaned = (host or "").strip()
    if not cleaned:
        raise SSRFProtectionError("Database host is required.")
    if len(cleaned) > 253 or any(
        c in cleaned for c in ("@", "://", "/", "?", "#", ";", " ", "\n", "\r", "\x00")
    ):
        raise SSRFProtectionError("Invalid database host format.")

    allow_public = os.getenv("ALLOW_PUBLIC_DB_HOSTS", "false").strip().lower() == "true"
    raw_allowlist = os.getenv("DB_HOST_ALLOWLIST", "").strip()
    allowlist = [x.strip() for x in raw_allowlist.split(",") if x.strip()] if raw_allowlist else []

    resolved_ips: List[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    literal_ip = _parse_numeric_or_literal_ip(cleaned)
    if literal_ip is not None:
        resolved_ips.append(literal_ip)
    else:
        try:
            infos = socket.getaddrinfo(cleaned, None, proto=socket.IPPROTO_TCP)
            for info in infos:
                addr_str = str(info[4][0]).split("%")[0]
                ip_obj = ipaddress.ip_address(addr_str)
                if ip_obj not in resolved_ips:
                    resolved_ips.append(ip_obj)
        except OSError as exc:
            if allowlist and _matches_allowlist(cleaned, [], allowlist):
                return []
            raise SSRFProtectionError(
                f"Could not resolve database host '{cleaned}': {exc}"
            ) from exc

    if not resolved_ips:
        raise SSRFProtectionError(f"Database host '{cleaned}' resolved to no IP addresses.")

    for ip in resolved_ips:
        ok, reason = _ip_allowed_by_ssrf_policy(ip, allow_public=allow_public)
        if not ok:
            raise SSRFProtectionError(reason)

    if allowlist and not _matches_allowlist(cleaned, resolved_ips, allowlist):
        raise SSRFProtectionError(f"Database host '{cleaned}' is not in DB_HOST_ALLOWLIST.")

    return [str(ip) for ip in resolved_ips]


def build_connection_url(
    db_type: str,
    host: str,
    port: Optional[int],
    database: str,
    username: str,
    password: str,
) -> str:
    """Build a SQLAlchemy-compatible connection URL for postgres or mysql/mariadb."""
    kind = db_type.strip().lower()
    if kind in ("postgres", "postgresql"):
        eff_port = port or 5432
        user_enc = quote_plus(username)
        pw_enc = quote_plus(password)
        db_enc = quote_plus(database.lstrip("/"))
        auth = f"{user_enc}:{pw_enc}@" if password else (f"{user_enc}@" if username else "")
        return f"postgresql://{auth}{host}:{eff_port}/{db_enc}"
    if kind in ("mysql", "mariadb"):
        eff_port = port or 3306
        user_enc = quote_plus(username)
        pw_enc = quote_plus(password)
        db_enc = quote_plus(database.lstrip("/"))
        auth = f"{user_enc}:{pw_enc}@" if password else (f"{user_enc}@" if username else "")
        return f"mysql://{auth}{host}:{eff_port}/{db_enc}"
    raise ConnectionConfigError(
        f"Unsupported database type '{db_type}'. Use sqlite, postgres, or mysql."
    )


def build_adapter_from_fields(
    conn_id: str,
    db_type: str,
    host: str = "",
    port: Optional[int] = None,
    database: str = "",
    username: str = "",
    password: str = "",
    ssl_mode: str = "",
) -> DatabaseAdapter:
    """Instantiate a DatabaseAdapter for sqlite, postgres, or mysql after validating host."""
    validate_connection_inputs(db_type, host=host, port=port, database=database, ssl_mode=ssl_mode)
    kind = db_type.strip().lower()
    if kind == "sqlite":
        resolved = resolve_database(database)
        return SQLiteAdapter(resolved.path, db_id=conn_id)

    validate_db_host(host)
    url = build_connection_url(
        kind, host=host, port=port, database=database, username=username, password=password
    )
    host_check = lambda: validate_db_host(host)  # noqa: E731
    if kind in ("postgres", "postgresql"):
        return PostgresAdapter(
            url=url, db_id=conn_id, ssl_mode=ssl_mode or None, host_validator=host_check
        )
    if kind in ("mysql", "mariadb"):
        return MySQLAdapter(
            url=url, db_id=conn_id, ssl_mode=ssl_mode or None, host_validator=host_check
        )
    raise ConnectionConfigError(f"Unsupported database type '{db_type}'.")


def inspect_account_privileges(adapter: DatabaseAdapter) -> Tuple[bool, Optional[str]]:
    """Inspect whether the connected DB account has write privileges.

    Returns (can_write, warning_message).
    """
    if adapter.dialect == "sqlite":
        return False, None

    if not hasattr(adapter, "get_engine"):
        return False, None

    from sqlalchemy import text

    engine = adapter.get_engine()  # type: ignore[attr-defined]
    try:
        with engine.connect() as conn:
            if adapter.dialect == "postgres":
                role_row = conn.execute(
                    text(
                        "SELECT rolsuper, rolcreatedb, rolcreaterole "
                        "FROM pg_roles WHERE rolname = current_user;"
                    )
                ).fetchone()
                if role_row and any(bool(x) for x in role_row):
                    return (
                        True,
                        "This PostgreSQL account has superuser/DDL privileges. "
                        "Create a dedicated read-only user for safer querying.",
                    )
                write_grants = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM information_schema.role_table_grants "
                        "WHERE grantee = current_user "
                        "AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE');"
                    )
                ).scalar()
                if write_grants and int(write_grants) > 0:
                    return (
                        True,
                        "This PostgreSQL account has table write privileges (INSERT/UPDATE/DELETE). "
                        "Create a dedicated read-only user for safer querying.",
                    )
                return False, None

            if adapter.dialect == "mysql":
                grant_rows = conn.execute(text("SHOW GRANTS FOR CURRENT_USER();")).fetchall()
                write_keywords = (
                    "ALL PRIVILEGES",
                    "INSERT",
                    "UPDATE",
                    "DELETE",
                    "DROP",
                    "ALTER",
                    "CREATE",
                )
                for row in grant_rows:
                    grant_str = str(row[0]).upper()
                    if any(kw in grant_str for kw in write_keywords):
                        return (
                            True,
                            "This MySQL account has write or DDL privileges. "
                            "Create a dedicated read-only user for safer querying.",
                        )
                return False, None
    except Exception as exc:
        logger.warning("Privilege inspection skipped: %s", scrub_dsn_credentials(str(exc)))
    return False, None


def render_readonly_user_sql(db_type: str, database: str) -> str:
    """Render least-privilege CREATE read-only user SQL from deploy/sql templates."""
    kind = db_type.strip().lower()
    safe_db = re.sub(r"[^a-zA-Z0-9_]", "_", (database or "app_db").strip()) or "app_db"
    if kind in ("postgres", "postgresql"):
        tpl_path = Path("deploy/sql/readonly_role_postgres.sql")
    elif kind in ("mysql", "mariadb"):
        tpl_path = Path("deploy/sql/readonly_role_mysql.sql")
    else:
        return "-- SQLite connections are opened in read-only URI mode (?mode=ro); no DB user is needed."
    if not tpl_path.exists():
        raise FileNotFoundError(f"Read-only SQL template missing: {tpl_path}")
    return tpl_path.read_text(encoding="utf-8").replace("<TARGET_DB>", safe_db)


class ConnectionManager:
    """Manages saved DB connections with Fernet-encrypted passwords at rest."""

    def __init__(self, store_path: Optional[str] = None) -> None:
        default_path = os.getenv("T2S_CONNECTIONS_FILE", "reports/connections.json")
        self.store_path = Path(store_path or default_path)
        self._ephemeral_key: Optional[bytes] = None
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.store_path = Path("/tmp/t2s_connections.json")
            self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _get_fernet(self) -> Fernet:
        raw_key = os.getenv("CONNECTION_ENC_KEY", "").strip()
        if raw_key:
            try:
                return Fernet(raw_key.encode("utf-8"))
            except Exception as exc:
                raise ConnectionConfigError(
                    "Invalid CONNECTION_ENC_KEY format; must be a valid 32-byte url-safe base64 Fernet key."
                ) from exc

        if is_production_env():
            raise ConnectionConfigError(
                "CONNECTION_ENC_KEY must be set in ENV=production to encrypt or decrypt connection passwords."
            )

        if self._ephemeral_key is None:
            logger.warning(
                "CONNECTION_ENC_KEY is not set; using an ephemeral in-memory key for dev connections."
            )
            self._ephemeral_key = Fernet.generate_key()
        return Fernet(self._ephemeral_key)

    def encrypt_password(self, password: str) -> str:
        """Encrypt a DB password with Fernet; empty passwords store empty string."""
        if not password:
            return ""
        return self._get_fernet().encrypt(password.encode("utf-8")).decode("utf-8")

    def decrypt_password(self, token: str) -> str:
        """Decrypt a stored Fernet password token."""
        if not token:
            return ""
        try:
            return self._get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ConnectionConfigError(
                "Failed to decrypt stored connection password (CONNECTION_ENC_KEY mismatch)."
            ) from exc

    def _read_all(self) -> Dict[str, Dict[str, Any]]:
        if not self.store_path.exists():
            return {}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_all(self, data: Dict[str, Dict[str, Any]]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(self.store_path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _public_view(record: Dict[str, Any]) -> Dict[str, Any]:
        """Return safe connection metadata — NEVER passwords, tokens, or DSNs."""
        return {
            "id": record["id"],
            "name": record["name"],
            "db_type": record["db_type"],
            "host": record.get("host", ""),
            "port": record.get("port", 0),
            "database": record.get("database", ""),
            "username": record.get("username", ""),
            "ssl_mode": record.get("ssl_mode", ""),
            "can_write": bool(record.get("can_write", False)),
            "privilege_warning": record.get("privilege_warning"),
            "created_at": record.get("created_at", ""),
        }

    def list_connections(self) -> List[Dict[str, Any]]:
        """List saved connections without passwords or DSNs."""
        records = self._read_all()
        return [self._public_view(rec) for rec in records.values()]

    def get_connection(self, conn_id: str) -> Optional[Dict[str, Any]]:
        """Return safe metadata for one connection."""
        rec = self._read_all().get(conn_id)
        return self._public_view(rec) if rec else None

    def save_connection(
        self,
        name: str,
        db_type: str,
        host: str = "",
        port: Optional[int] = None,
        database: str = "",
        username: str = "",
        password: str = "",
        can_write: bool = False,
        privilege_warning: Optional[str] = None,
        ssl_mode: str = "",
    ) -> Dict[str, Any]:
        """Encrypt password and persist connection record."""
        max_conns = int(os.getenv("MAX_SAVED_CONNECTIONS", "20"))
        records = self._read_all()
        if len(records) >= max_conns:
            raise ConnectionConfigError(
                f"Maximum saved connections limit ({max_conns}) reached. Delete an unused connection first."
            )

        slug_base = re.sub(r"[^a-zA-Z0-9_-]", "_", (name or database or db_type).strip())[:48]
        conn_id = slug_base.strip("_") or "db_conn"
        if conn_id in records:
            idx = 2
            while f"{conn_id}_{idx}" in records:
                idx += 1
            conn_id = f"{conn_id}_{idx}"

        kind = db_type.strip().lower()
        eff_port = port or (
            5432
            if kind in ("postgres", "postgresql")
            else 3306
            if kind in ("mysql", "mariadb")
            else 0
        )
        enc_pw = self.encrypt_password(password)
        record = {
            "id": conn_id,
            "name": name.strip() or conn_id,
            "db_type": "postgres"
            if kind in ("postgres", "postgresql")
            else "mysql"
            if kind in ("mysql", "mariadb")
            else "sqlite",
            "host": host.strip(),
            "port": eff_port,
            "database": database.strip(),
            "username": username.strip(),
            "ssl_mode": (ssl_mode or "").strip().lower(),
            "encrypted_password": enc_pw,
            "can_write": bool(can_write),
            "privilege_warning": privilege_warning,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        records[conn_id] = record
        self._write_all(records)
        return self._public_view(record)

    def rotate_encryption_key(self, old_key: str, new_key: str) -> int:
        """Re-encrypt all stored connection passwords from old_key to new_key."""
        try:
            old_f = Fernet(old_key.strip().encode("utf-8"))
            new_f = Fernet(new_key.strip().encode("utf-8"))
        except Exception as exc:
            raise ConnectionConfigError(f"Invalid Fernet key during rotation: {exc}") from exc

        records = self._read_all()
        rotated = 0
        for rec in records.values():
            tok = rec.get("encrypted_password", "")
            if tok:
                plain = old_f.decrypt(tok.encode("utf-8"))
                rec["encrypted_password"] = new_f.encrypt(plain).decode("utf-8")
                rotated += 1
        self._write_all(records)
        return rotated

    def delete_connection(self, conn_id: str) -> bool:
        """Delete a saved connection by ID."""
        records = self._read_all()
        if conn_id not in records:
            return False
        del records[conn_id]
        self._write_all(records)
        return True

    def load_saved_adapters(self) -> List[Tuple[str, DatabaseAdapter]]:
        """Rehydrate saved connections into DatabaseAdapters on server startup."""
        records = self._read_all()
        loaded: List[Tuple[str, DatabaseAdapter]] = []
        for conn_id, rec in records.items():
            try:
                pw = self.decrypt_password(rec.get("encrypted_password", ""))
                adapter = build_adapter_from_fields(
                    conn_id=conn_id,
                    db_type=rec["db_type"],
                    host=rec.get("host", ""),
                    port=rec.get("port"),
                    database=rec.get("database", ""),
                    username=rec.get("username", ""),
                    password=pw,
                    ssl_mode=rec.get("ssl_mode", ""),
                )
                loaded.append((conn_id, adapter))
            except Exception as exc:
                logger.warning(
                    "Could not load saved connection '%s': %s",
                    conn_id,
                    scrub_dsn_credentials(str(exc)),
                )
        return loaded
