"""Rotate CONNECTION_ENC_KEY for saved connections in reports/connections.json."""

import argparse
import base64
import os
import secrets
import sys
from pathlib import Path

from t2s.serving.connections import ConnectionManager


def main() -> int:
    """Re-encrypt all saved database passwords from --old-key to --new-key (or generate one)."""
    parser = argparse.ArgumentParser(description="Rotate CONNECTION_ENC_KEY for saved connections.")
    parser.add_argument(
        "--store", default=os.getenv("T2S_CONNECTIONS_FILE", "reports/connections.json")
    )
    parser.add_argument("--old-key", default=os.getenv("OLD_CONNECTION_ENC_KEY", ""))
    parser.add_argument("--new-key", default=os.getenv("NEW_CONNECTION_ENC_KEY", ""))
    args = parser.parse_args()

    if not args.old_key:
        print("Error: --old-key (or OLD_CONNECTION_ENC_KEY env var) is required.", file=sys.stderr)
        return 1

    new_key = args.new_key.strip() or base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(
        "utf-8"
    )
    mgr = ConnectionManager(store_path=str(Path(args.store)))
    count = mgr.rotate_encryption_key(args.old_key, new_key)
    print(f"Rotated encryption key for {count} connection(s).")
    if not args.new_key:
        print(f"NEW_CONNECTION_ENC_KEY={new_key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
