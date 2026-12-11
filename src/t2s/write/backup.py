"""SQLite online backup snapshots and /undo restore (retains last 10 snapshots)."""

import datetime
import os
import sqlite3
from pathlib import Path
from typing import List, Optional

MAX_BACKUPS_TO_KEEP = 10


def get_backup_dir() -> Path:
    """Return snapshot directory (~/.t2s/backups), overridable via T2S_BACKUP_DIR."""
    override = os.getenv("T2S_BACKUP_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".t2s" / "backups"


def create_backup_snapshot(db_path: Path, backup_dir: Optional[Path] = None) -> Path:
    """Snapshot `db_path` atomically via SQLite online backup API; prune beyond 10 copies."""
    target_dir = backup_dir or get_backup_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_stem = db_path.stem.replace(" ", "_")
    snap_path = target_dir / f"{safe_stem}-{ts}.sqlite"

    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(snap_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    # Prune oldest beyond MAX_BACKUPS_TO_KEEP for this database
    existing = list_backups(db_path, backup_dir=target_dir)
    if len(existing) > MAX_BACKUPS_TO_KEEP:
        for old in existing[MAX_BACKUPS_TO_KEEP:]:
            old.unlink(missing_ok=True)

    return snap_path


def list_backups(db_path: Path, backup_dir: Optional[Path] = None) -> List[Path]:
    """List backup snapshots for `db_path`, newest first."""
    target_dir = backup_dir or get_backup_dir()
    if not target_dir.is_dir():
        return []
    safe_stem = db_path.stem.replace(" ", "_")
    snaps = sorted(
        target_dir.glob(f"{safe_stem}-*.sqlite"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return snaps


def restore_latest_snapshot(db_path: Path, backup_dir: Optional[Path] = None) -> Optional[Path]:
    """Restore the newest snapshot onto `db_path` using SQLite online backup API."""
    snaps = list_backups(db_path, backup_dir=backup_dir)
    if not snaps:
        return None
    latest = snaps[0]
    src = sqlite3.connect(str(latest))
    dst = sqlite3.connect(str(db_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    latest.unlink(missing_ok=True)
    return latest
