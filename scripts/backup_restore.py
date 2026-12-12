"""Backup and restore audit DB, JSONL logs, and encrypted connection store."""

import argparse
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List


DEFAULT_FILES = [
    "reports/audit_log.db",
    "reports/audit_events.jsonl",
    "reports/connections.json",
]


def create_backup(output_dir: Path, files: List[str] = DEFAULT_FILES) -> Path:
    """Archive existing operational state files into a timestamped .tar.gz bundle."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_path = output_dir / f"t2s_backup_{ts}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for rel in files:
            p = Path(rel)
            if p.exists():
                tar.add(p, arcname=p.as_posix())
    return archive_path


def restore_backup(archive_path: Path, dest_dir: Path = Path(".")) -> List[str]:
    """Restore backed-up operational state files safely (preventing path traversal)."""
    restored: List[str] = []
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar.getmembers():
            target = (dest_resolved / member.name).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise ValueError(f"Unsafe path in backup archive: {member.name}")
            if member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(member)
                if src is not None:
                    target.write_bytes(src.read())
                    restored.append(member.name)
    return restored


def main() -> int:
    """CLI entrypoint for backup and restore operations."""
    parser = argparse.ArgumentParser(description="Backup or restore audit DB and connection store.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    b_p = sub.add_parser("backup", help="Create compressed backup archive")
    b_p.add_argument("--out-dir", default="reports/backups")

    r_p = sub.add_parser("restore", help="Restore from backup archive")
    r_p.add_argument("--archive", required=True)
    r_p.add_argument("--dest", default=".")

    args = parser.parse_args()
    if args.cmd == "backup":
        arc = create_backup(Path(args.out_dir))
        print(f"Backup created: {arc}")
        return 0
    if args.cmd == "restore":
        files = restore_backup(Path(args.archive), Path(args.dest))
        print(f"Restored {len(files)} file(s): {', '.join(files)}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
