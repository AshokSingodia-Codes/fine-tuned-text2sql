"""Shared SQLite database file resolution and validation."""

import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

SUPPORTED_SQLITE_EXTENSIONS = (".sqlite", ".sqlite3", ".db", ".db3")
_SQLITE_MAGIC = b"SQLite format 3\x00"


class DatabaseError(Exception):
    """User-friendly database resolution or validation error."""


@dataclass
class ResolvedDb:
    """Resolved database handle returned cleanly across CLI, API, and registry."""

    db_id: str
    path: Path
    dialect: str = "sqlite"
    tables: List[str] = field(default_factory=list)
    source: str = "file"


def _repo_seeds_dir() -> Optional[Path]:
    here = Path(__file__).resolve()
    for parent in here.parents:
        seeds = parent / "db" / "seeds"
        if seeds.is_dir():
            return seeds
    local = Path("db/seeds")
    return local if local.is_dir() else None


def verify_sqlite_file(path: Path) -> List[str]:
    """Verify SQLite3 magic header and return non-internal table names."""
    if not path.exists():
        raise DatabaseError(
            f"Database file not found: '{path}'. Check the file path or pass --db /path/to/file.sqlite."
        )
    if not path.is_file():
        raise DatabaseError(f"Expected a SQLite database file, got directory/non-file: '{path}'.")

    try:
        with open(path, "rb") as f:
            header = f.read(16)
    except OSError as exc:
        raise DatabaseError(f"Cannot read database file '{path}': {exc}") from exc

    if header != _SQLITE_MAGIC:
        raise DatabaseError(f"File '{path.name}' is not a valid SQLite3 database (invalid header).")

    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        tables = [row[0] for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        raise DatabaseError(f"Failed to inspect SQLite database '{path.name}': {exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if not tables:
        raise DatabaseError(
            f"Database '{path.name}' contains no tables. Connect a SQLite database with at least one table."
        )
    return tables


def _looks_like_file_path(value: str) -> bool:
    if any(sep in value for sep in ("/", "\\")) or value.startswith("~") or value.startswith("."):
        return True
    lower = value.lower()
    if any(lower.endswith(ext) for ext in SUPPORTED_SQLITE_EXTENSIONS):
        return True
    return Path(value).expanduser().is_file()


def _find_in_directory(base_dir: Path, db_id: str) -> Optional[Path]:
    if not base_dir.is_dir():
        return None
    base_resolved = base_dir.resolve()
    for ext in SUPPORTED_SQLITE_EXTENSIONS:
        flat = (base_dir / f"{db_id}{ext}").resolve()
        if flat.is_file() and base_resolved in flat.parents:
            return flat
        nested = (base_dir / db_id / f"{db_id}{ext}").resolve()
        if nested.is_file() and base_resolved in nested.parents:
            return nested
    return None


def resolve_database(
    path_or_id: str,
    db_base_dir: Optional[str] = None,
    upload_dirs: Optional[Sequence[Path]] = None,
    check_demo_allowlist: bool = False,
) -> ResolvedDb:
    """Resolve a database path (with spaces, ~, .sqlite/.sqlite3/.db/.db3) or db_id.

    Raises DatabaseError with a friendly one-line message on missing/invalid databases.
    """
    raw = (path_or_id or "").strip()
    if not raw:
        raise DatabaseError("Empty database path or ID. Provide --db /path/to/database.sqlite.")

    # Direct file path mode
    if _looks_like_file_path(raw):
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        resolved_path = candidate.resolve()
        tables = verify_sqlite_file(resolved_path)
        return ResolvedDb(
            db_id=resolved_path.stem,
            path=resolved_path,
            dialect="sqlite",
            tables=tables,
            source="file",
        )

    # Registry / db_id lookup mode (path traversal guard)
    if ".." in raw or "/" in raw or "\\" in raw or "\x00" in raw:
        raise DatabaseError(
            f"Invalid database identifier '{raw}'. Use alphanumeric characters or a file path."
        )

    upload_list = list(upload_dirs or [])

    if check_demo_allowlist and os.getenv("APP_PROFILE", "").lower() == "demo":
        allowed_demo = [
            d.strip() for d in os.getenv("DEMO_DB_ALLOWLIST", "chinook_1").split(",") if d.strip()
        ]
        if raw not in allowed_demo:
            for udir in upload_list:
                found = _find_in_directory(udir, raw)
                if found is not None:
                    tables = verify_sqlite_file(found)
                    return ResolvedDb(
                        db_id=raw, path=found, dialect="sqlite", tables=tables, source="uploaded"
                    )
            raise DatabaseError(f"Database '{raw}' is not permitted in demo profile.")

    if db_base_dir:
        found = _find_in_directory(Path(db_base_dir), raw)
        if found is not None:
            tables = verify_sqlite_file(found)
            return ResolvedDb(
                db_id=raw, path=found, dialect="sqlite", tables=tables, source="builtin"
            )

    for udir in upload_list:
        found = _find_in_directory(udir, raw)
        if found is not None:
            tables = verify_sqlite_file(found)
            return ResolvedDb(
                db_id=raw, path=found, dialect="sqlite", tables=tables, source="uploaded"
            )

    seeds_dir = _repo_seeds_dir()
    if seeds_dir is not None:
        found = _find_in_directory(seeds_dir, raw)
        if found is not None:
            tables = verify_sqlite_file(found)
            return ResolvedDb(db_id=raw, path=found, dialect="sqlite", tables=tables, source="seed")
        if raw == "chinook_1":
            found_chinook = _find_in_directory(seeds_dir, "chinook")
            if found_chinook is not None:
                tables = verify_sqlite_file(found_chinook)
                return ResolvedDb(
                    db_id="chinook_1",
                    path=found_chinook,
                    dialect="sqlite",
                    tables=tables,
                    source="seed",
                )

    raise DatabaseError(
        f"Database '{raw}' not found. Pass an existing .sqlite/.sqlite3/.db file path or place it in DB_DIR."
    )


def discover_sqlite_databases(search_dirs: Sequence[Path]) -> List[Path]:
    """Find valid SQLite files across directories across all supported extensions."""
    found: List[Path] = []
    seen: set[Path] = set()
    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        for ext in SUPPORTED_SQLITE_EXTENSIONS:
            for p in sorted(sdir.glob(f"*{ext}")):
                rp = p.resolve()
                if rp not in seen and not p.name.startswith("scratch_"):
                    seen.add(rp)
                    found.append(rp)
    return found
