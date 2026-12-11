#!/usr/bin/env python3
"""Text-to-SQL CLI wrapper delegating to `t2s.cli.main`."""

import sys

from t2s.cli.main import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
