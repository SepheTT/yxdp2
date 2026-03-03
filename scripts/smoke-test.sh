#!/usr/bin/env bash
# Smoke test for Docker Compose deployment.
# Environment variables:
#   SMOKE_BACKEND_URL    — backend base URL        (default: http://localhost:8000)
#   SMOKE_PROXY_URL      — hmac-proxy base URL     (default: http://localhost:9000)
#   SMOKE_FRONTEND_URL   — frontend base URL       (default: http://localhost:3000)
#   SMOKE_PG_CONTAINER   — postgres container name (default: pharmacy_review_pg)
#   SMOKE_REDIS_CONTAINER — redis container name   (default: pharmacy_review_redis)
#   SMOKE_PROXY_CONTAINER — proxy container name   (default: yxdp2-hmac-proxy)
#   SMOKE_ALLOW_UNBOUND=1 — tolerate IDENTITY_NOT_BOUND in MCP check (local dev only)
set -euo pipefail

BACKEND_URL="${SMOKE_BACKEND_URL:-http://localhost:8000}"
PROXY_URL="${SMOKE_PROXY_URL:-http://localhost:9000}"
FRONTEND_URL="${SMOKE_FRONTEND_URL:-http://localhost:3000}"

containers=(
  "${SMOKE_PG_CONTAINER:-pharmacy_review_pg}"
  "${SMOKE_REDIS_CONTAINER:-pharmacy_review_redis}"
  "${SMOKE_PROXY_CONTAINER:-yxdp2-hmac-proxy}"
)

echo "=== 1) 核心容器健康状态 ==="
for c in "${containers[@]}"; do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$c")
  echo "$c => $st"
  if [[ "$st" != "healthy" ]]; then
    echo "FAIL: $c is not healthy (got: $st)"
    exit 1
  fi
done

# backend container name varies (docker compose generates it)
backend_st=$(docker compose ps backend --format json | python3 -c "
import json,sys
data = json.loads(sys.stdin.read())
# docker compose v2 may return a list or single object
if isinstance(data, list): data = data[0]
print(data.get('Health','unknown'))
")
echo "backend => $backend_st"
if [[ "$backend_st" != "healthy" ]]; then
  echo "FAIL: backend is not healthy (got: $backend_st)"
  exit 1
fi

echo "=== 2) backend /health ==="
curl -fsS "${BACKEND_URL}/health" | python3 -c "
import json,sys; d=json.load(sys.stdin); assert d['status']=='ok', d
"
echo " ok"

echo "=== 3) hmac-proxy /health ==="
curl -fsS "${PROXY_URL}/health" | python3 -c "
import json,sys; d=json.load(sys.stdin); assert d['status']=='ok', d
"
echo " ok"

echo "=== 4) MCP 真实链路（必须经 hmac-proxy + tools/call） ==="
code=$(curl -sS -o /tmp/mcp_smoke.json -w '%{http_code}' \
  -X POST "${PROXY_URL}/" \
  -H 'Content-Type: application/json' \
  -d '{
    "jsonrpc":"2.0",
    "id":1,
    "method":"tools/call",
    "params":{
      "name":"search_kb",
      "arguments":{"query":"阿司匹林","top_k":1}
    }
  }')

if [[ "$code" != "200" ]]; then
  echo "FAIL: MCP tools/call returned HTTP $code"
  cat /tmp/mcp_smoke.json
  exit 1
fi

python3 -c "
import json,sys
d = json.load(open('/tmp/mcp_smoke.json'))
assert d.get('jsonrpc') == '2.0', f'bad jsonrpc: {d}'
# Default: error = failure (strict). No errors are accepted unless explicitly opted in.
# In local dev without im_binding rows, set SMOKE_ALLOW_UNBOUND=1 to tolerate
# IDENTITY_NOT_BOUND (-32001) — the chain itself is healthy, just no binding row.
import os
ACCEPTABLE_ERRORS = set()
if os.environ.get('SMOKE_ALLOW_UNBOUND') == '1':
    ACCEPTABLE_ERRORS.add((-32001, 'IDENTITY_NOT_BOUND'))
if 'error' in d:
    ec = d['error'].get('code', 0)
    err_code = d['error'].get('data', {}).get('error_code', '') if isinstance(d['error'].get('data'), dict) else ''
    # Also check message for error_code (backend may embed it differently)
    msg = d['error'].get('message', '')
    pair = (ec, err_code or msg)
    if pair not in ACCEPTABLE_ERRORS:
        print(f'FAIL: MCP error not in whitelist: code={ec} error_code={err_code} msg={msg}', file=sys.stderr)
        print(json.dumps(d, indent=2, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    print(f'  note: accepted known-safe error ({ec}, {err_code or msg}) — chain is healthy', file=sys.stderr)
else:
    assert 'result' in d, f'no result or error: {d}'
"
echo " ok (HTTP $code, valid JSON-RPC response)"

echo "=== 5) 前端可达性 ==="
curl -fsS "${FRONTEND_URL}" >/dev/null
echo " ok"

echo ""
echo "=== Smoke test passed ==="
