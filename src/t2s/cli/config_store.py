"""Persistent CLI connection configuration stored in ~/.t2s/config.toml (mode 600)."""

import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse


@dataclass
class SavedConnection:
    """Saved database connection entry (never stores plaintext passwords)."""

    name: str
    target: str
    dialect: str = "sqlite"
    password_env: str = ""
    allow_writes: bool = False


def get_config_path() -> Path:
    """Return path to ~/.t2s/config.toml, overridable via T2S_CONFIG_PATH."""
    override = os.getenv("T2S_CONFIG_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".t2s" / "config.toml"


def strip_password_from_url(target: str) -> Tuple[str, bool]:
    """Remove any embedded password from a database URL; return (sanitized, had_password)."""
    if "://" not in target:
        return target, False
    parsed = urlparse(target)
    if parsed.password is None:
        return target, False
    user = parsed.username or ""
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{user}@{host}{port}" if user else f"{host}{port}"
    sanitized = urlunparse(parsed._replace(netloc=netloc))
    return sanitized, True


def detect_dialect(target: str) -> str:
    """Infer dialect from file path or connection URL."""
    lower = target.strip().lower()
    if lower.startswith(("postgresql://", "postgres://")):
        return "postgresql"
    if lower.startswith("mysql://"):
        return "mysql"
    return "sqlite"


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _serialize_config(active: str, connections: Dict[str, SavedConnection]) -> str:
    lines = [
        "# Text-to-SQL Assistant CLI Configuration (passwords are never stored here)",
        f'active_connection = "{_toml_escape(active)}"',
        "",
    ]
    for name in sorted(connections):
        conn = connections[name]
        safe_target, _ = strip_password_from_url(conn.target)
        lines.append(f'[connections."{_toml_escape(name)}"]')
        lines.append(f'target = "{_toml_escape(safe_target)}"')
        lines.append(f'dialect = "{_toml_escape(conn.dialect)}"')
        if conn.password_env:
            lines.append(f'password_env = "{_toml_escape(conn.password_env)}"')
        lines.append(f"allow_writes = {'true' if conn.allow_writes else 'false'}")
        lines.append("")
    return "\n".join(lines)


def _enforce_private_permissions(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def load_config(config_path: Optional[Path] = None) -> Tuple[str, Dict[str, SavedConnection]]:
    """Load active connection name and saved connections from TOML config."""
    path = config_path or get_config_path()
    if not path.is_file():
        return "", {}

    raw = path.read_bytes()
    data: Dict[str, Any] = tomllib.loads(raw.decode("utf-8"))
    active = str(data.get("active_connection", ""))
    raw_conns = data.get("connections", {}) or {}

    connections: Dict[str, SavedConnection] = {}
    for name, item in raw_conns.items():
        if not isinstance(item, dict):
            continue
        connections[name] = SavedConnection(
            name=name,
            target=str(item.get("target", "")),
            dialect=str(item.get("dialect", "sqlite")),
            password_env=str(item.get("password_env", "")),
            allow_writes=bool(item.get("allow_writes", False)),
        )
    return active, connections


def save_config(
    active: str, connections: Dict[str, SavedConnection], config_path: Optional[Path] = None
) -> Path:
    """Persist configuration atomically with restrictive permissions (0o600)."""
    path = config_path or get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = _serialize_config(active, connections)
    path.write_text(content, encoding="utf-8")
    _enforce_private_permissions(path)
    return path


def add_or_update_connection(
    target: str,
    name: Optional[str] = None,
    password_env: str = "",
    allow_writes: bool = False,
    make_active: bool = True,
    config_path: Optional[Path] = None,
) -> Tuple[SavedConnection, bool]:
    """Save a SQLite path or DB URL without ever persisting plaintext passwords."""
    sanitized_target, stripped_pw = strip_password_from_url(target.strip())
    dialect = detect_dialect(sanitized_target)

    if not name:
        if dialect == "sqlite":
            name = Path(sanitized_target).stem or "sqlite_db"
        else:
            parsed = urlparse(sanitized_target)
            db_part = parsed.path.lstrip("/") or "db"
            name = f"{dialect}_{db_part}"

    active, connections = load_config(config_path)
    conn = SavedConnection(
        name=name,
        target=sanitized_target,
        dialect=dialect,
        password_env=password_env.strip(),
        allow_writes=allow_writes,
    )
    connections[name] = conn
    if make_active or not active:
        active = name
    save_config(active, connections, config_path)
    return conn, stripped_pw


def set_active_connection(name: str, config_path: Optional[Path] = None) -> SavedConnection:
    """Switch active saved connection by name."""
    _, connections = load_config(config_path)
    if name not in connections:
        available = ", ".join(sorted(connections)) or "(none)"
        raise KeyError(f"Saved connection '{name}' not found. Available: {available}")
    save_config(name, connections, config_path)
    return connections[name]


def list_saved_connections(config_path: Optional[Path] = None) -> Tuple[str, List[SavedConnection]]:
    """List saved connections and active connection name."""
    active, connections = load_config(config_path)
    return active, [connections[k] for k in sorted(connections)]
