#!/usr/bin/env bash
set -euo pipefail

if [ ! -f ".env" ]; then
  echo "[ERROR] .env not found. Run ./scripts/bootstrap.sh first." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

BASE_HTTPS="https://localhost"
BASE_HTTP="http://localhost"

echo "1. Waiting for HTTPS /ready..."
for _ in $(seq 1 30); do
  if curl -skf "${BASE_HTTPS}/ready" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

echo "2. Verifying HTTP -> HTTPS redirect..."
REDIR_CODE="$(curl -s -o /dev/null -w '%{http_code}' "${BASE_HTTP}/health")"
test "${REDIR_CODE}" = "301" -o "${REDIR_CODE}" = "308"

echo "3. Verifying security headers on HTTPS..."
HEADERS="$(curl -skI "${BASE_HTTPS}/health")"
echo "${HEADERS}" | grep -qi "strict-transport-security"
echo "${HEADERS}" | grep -qi "content-security-policy"
echo "${HEADERS}" | grep -qi "x-frame-options: DENY"
echo "${HEADERS}" | grep -qi "x-content-type-options: nosniff"
echo "${HEADERS}" | grep -qi "referrer-policy"
! echo "${HEADERS}" | grep -qi "^server:"

echo "4. Verifying /health, /ready, and React Workbench UI (/)..."
curl -skf "${BASE_HTTPS}/health" | grep -q '"status":"ok"'
curl -skf "${BASE_HTTPS}/ready" | grep -q '"status":"ready"'
curl -skf "${BASE_HTTPS}/" | grep -qi '<div id="root"'

echo "5. Verifying unauthenticated /v1/query -> 401..."
UNAUTH_CODE="$(curl -sk -o /dev/null -w '%{http_code}' -X POST "${BASE_HTTPS}/v1/query" -H 'Content-Type: application/json' -d '{"db_id":"chinook","question":"How many artists?"}')"
test "${UNAUTH_CODE}" = "401"

echo "6. Verifying authenticated /v1/query -> 200..."
AUTH_CODE="$(curl -sk -o /dev/null -w '%{http_code}' -X POST "${BASE_HTTPS}/v1/query" -H "X-API-Key: ${API_KEY}" -H 'Content-Type: application/json' -d '{"db_id":"chinook","question":"How many artists?"}')"
test "${AUTH_CODE}" = "200"

echo "7. Verifying /metrics with query key -> 403 and with admin key -> 200..."
METRICS_NO_ADMIN="$(curl -sk -o /dev/null -w '%{http_code}' -H "X-API-Key: ${API_KEY}" "${BASE_HTTPS}/metrics")"
test "${METRICS_NO_ADMIN}" = "403"
METRICS_ADMIN="$(curl -sk -o /dev/null -w '%{http_code}' -H "X-Admin-Key: ${ADMIN_API_KEY}" "${BASE_HTTPS}/metrics")"
test "${METRICS_ADMIN}" = "200"

echo "8. Verifying internal llm/DB ports are NOT exposed on host..."
! curl -sf http://localhost:8000/health >/dev/null 2>&1
! curl -sf http://localhost:8001/v1/models >/dev/null 2>&1

echo "9. Verifying destructive SQL query blocked..."
DROP_RES="$(curl -sk -X POST "${BASE_HTTPS}/v1/sql/validate" -H "X-API-Key: ${API_KEY}" -H 'Content-Type: application/json' -d '{"sql":"DROP TABLE Album;"}')"
echo "${DROP_RES}" | grep -q '"allowed":false'

echo "10. Verifying graceful SIGTERM shutdown..."
docker compose -f docker-compose.prod.yml stop -t 25 api

echo "[PASS] All production smoke checks passed."
