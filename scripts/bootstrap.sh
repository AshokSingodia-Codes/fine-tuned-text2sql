#!/usr/bin/env bash
set -euo pipefail

if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] Docker is required for production deployment. Install Docker and retry." >&2
  exit 1
fi

if [ -f ".env" ]; then
  echo "[INFO] .env already exists; leaving existing secrets untouched."
  exit 0
fi

if [ ! -f ".env.prod.example" ]; then
  echo "[ERROR] Missing .env.prod.example template." >&2
  exit 1
fi

PY_BIN=""
for cand in python3 python ".venv/Scripts/python.exe" ".venv/bin/python"; do
  if command -v "${cand}" >/dev/null 2>&1 && "${cand}" -c "import sys" >/dev/null 2>&1; then
    PY_BIN="${cand}"
    break
  fi
done
if [ -z "${PY_BIN}" ]; then
  echo "[ERROR] Python 3 is required for bootstrap." >&2
  exit 1
fi

gen_key() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  else
    "${PY_BIN}" -c "import secrets; print(secrets.token_hex(24))"
  fi
}

QUERY_KEY="$(gen_key)"
ADMIN_KEY="$(gen_key)"
ENC_KEY="$("${PY_BIN}" -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')"

cp .env.prod.example .env
"${PY_BIN}" - <<EOF
from pathlib import Path
p = Path(".env")
txt = p.read_text(encoding="utf-8")
txt = txt.replace("REPLACE_WITH_BOOTSTRAP_GENERATED_QUERY_KEY", "${QUERY_KEY}")
txt = txt.replace("REPLACE_WITH_BOOTSTRAP_GENERATED_ADMIN_KEY", "${ADMIN_KEY}")
txt = txt.replace("REPLACE_WITH_BOOTSTRAP_GENERATED_ENC_KEY", "${ENC_KEY}")
p.write_text(txt, encoding="utf-8")
EOF
chmod 600 .env || true

echo "[OK] Created .env from .env.prod.example with freshly generated keys."
echo "     Save these keys now (they will not be printed again):"
echo "     API_KEY=${QUERY_KEY}"
echo "     ADMIN_API_KEY=${ADMIN_KEY}"
echo "     CONNECTION_ENC_KEY=${ENC_KEY}"
echo ""
echo "Next step: make prod-up"
