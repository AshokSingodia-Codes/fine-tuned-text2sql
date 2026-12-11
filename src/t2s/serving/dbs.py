"""Database registry for demo and local SQLite databases."""

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from t2s.data.schema import get_sqlite_schema_ddl
from t2s.db.resolve import (
    SUPPORTED_SQLITE_EXTENSIONS,
    DatabaseError,
    resolve_database,
)


class DatabaseRegistry:
    """Registry managing built-in, Spider, and user-uploaded SQLite databases."""

    def __init__(self, db_base_dir: str = "data/raw/spider/database") -> None:
        self.db_base_dir = Path(db_base_dir)
        self._upload_dirs: list[Path] = []
        self._registered_files: Dict[str, Path] = {}

    def register_upload_dir(self, upload_dir: str) -> None:
        """Register an additional directory that contains user-uploaded SQLite files."""
        p = Path(upload_dir)
        if p not in self._upload_dirs:
            self._upload_dirs.append(p)

    def register_db_file(self, db_path: str, db_id: Optional[str] = None) -> str:
        """Register an individual SQLite file (supports spaces and .db/.sqlite3)."""
        resolved = resolve_database(db_path)
        key = db_id or resolved.db_id
        self._registered_files[key] = resolved.path
        return key

    def get_db_info_from_path(self, db_path: str, db_id: str) -> dict:
        """Return db info dict directly from a file path."""
        tables: list[str] = []
        try:
            conn = sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = [r[0] for r in cursor.fetchall() if not r[0].startswith("sqlite_")]
            conn.close()
        except Exception:
            tables = []
        p = Path(db_path)
        size_bytes = p.stat().st_size if p.exists() else 0
        return {
            "db_id": db_id,
            "table_count": len(tables),
            "tables": tables,
            "size_bytes": size_bytes,
            "source": "uploaded",
        }

    def list_databases(self) -> List[Dict[str, Any]]:
        seen_dbs: set[str] = set()
        dbs: List[Dict[str, Any]] = []

        for db_id, fpath in self._registered_files.items():
            if db_id not in seen_dbs and fpath.exists():
                info = self.get_db_info_from_path(str(fpath), db_id)
                info["source"] = "file"
                seen_dbs.add(db_id)
                dbs.append(info)

        if self.db_base_dir.exists():
            for ext in SUPPORTED_SQLITE_EXTENSIONS:
                for p in sorted(self.db_base_dir.glob(f"*/*{ext}")):
                    db_id = p.parent.name
                    if db_id not in seen_dbs:
                        info = self.get_db_info(db_id)
                        if info is not None:
                            seen_dbs.add(db_id)
                            dbs.append(info)

                for p in sorted(self.db_base_dir.glob(f"*{ext}")):
                    db_id = p.stem
                    if db_id not in seen_dbs:
                        info = self.get_db_info(db_id)
                        if info is not None:
                            seen_dbs.add(db_id)
                            dbs.append(info)

        for upload_dir in self._upload_dirs:
            if not upload_dir.exists():
                continue
            for ext in SUPPORTED_SQLITE_EXTENSIONS:
                for p in sorted(upload_dir.glob(f"*{ext}")):
                    db_id = p.stem
                    if db_id not in seen_dbs:
                        info = self.get_db_info_from_path(str(p), db_id)
                        seen_dbs.add(db_id)
                        dbs.append(info)

        seeds_dir = Path("db/seeds")
        if seeds_dir.exists():
            for ext in SUPPORTED_SQLITE_EXTENSIONS:
                for p in sorted(seeds_dir.glob(f"*{ext}")):
                    db_id = p.stem
                    alias_ids = [db_id]
                    if db_id == "chinook":
                        alias_ids.append("chinook_1")
                    for aid in alias_ids:
                        if aid not in seen_dbs:
                            info = self.get_db_info_from_path(str(p), aid)
                            seen_dbs.add(aid)
                            dbs.append(info)

        return dbs

    def get_db_path(self, db_id: str) -> Optional[Path]:
        if db_id in self._registered_files:
            fpath = self._registered_files[db_id]
            return fpath if fpath.exists() else None
        try:
            resolved = resolve_database(
                db_id,
                db_base_dir=str(self.db_base_dir),
                upload_dirs=self._upload_dirs,
                check_demo_allowlist=True,
            )
            return resolved.path
        except DatabaseError:
            return None

    def get_db_info(self, db_id: str) -> Optional[Dict[str, Any]]:
        db_path = self.get_db_path(db_id)
        if not db_path:
            return None

        tables: List[str] = []
        try:
            conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = [row[0] for row in cursor.fetchall() if not row[0].startswith("sqlite_")]
            conn.close()
        except Exception:
            tables = []

        size_bytes = db_path.stat().st_size if db_path.exists() else 0
        return {
            "db_id": db_id,
            "table_count": len(tables),
            "tables": tables,
            "size_bytes": size_bytes,
            "source": "builtin",
        }

    def get_schema_ddl(self, db_id: str, include_sample_rows: bool = False) -> str:
        db_path = self.get_db_path(db_id)
        if not db_path:
            raise FileNotFoundError(f"Database '{db_id}' not found")
        return get_sqlite_schema_ddl(str(db_path), include_sample_rows=include_sample_rows)
