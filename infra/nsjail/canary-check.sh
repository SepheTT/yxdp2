#!/bin/bash
# ── Rootfs Canary Check ──
# Run after rootfs upgrades to verify the new runtime works end-to-end.
# Exercises real API endpoints with managed canary skills.
#
# Prerequisites:
#   - /etc/backend/canary.env with skill IDs and auth token
#   - Backend running with FEATURE_GENERAL_ENGINE=true
#   - Canary skills installed under system user
#
# Usage:
#   ./canary-check.sh              # production (Bearer token)
#   AUTH_DEBUG=1 ./canary-check.sh  # local/debug (X-User-Id header)
set -euo pipefail

# ── Load canary config ──
CANARY_ENV="${CANARY_ENV:-/etc/backend/canary.env}"
if [ -f "$CANARY_ENV" ]; then
    # shellcheck source=/dev/null
    source "$CANARY_ENV"
else
    echo "ERROR: $CANARY_ENV not found"
    echo "Expected vars: CANARY_PYTHON_SKILL, CANARY_NODE_SKILL, CANARY_BUNDLE_SKILL, CANARY_USER_TOKEN, CANARY_API"
    exit 1
fi

CANARY_API="${CANARY_API:-http://localhost:8000/api/v1}"

# ── Auth mode ──
if [ "${AUTH_DEBUG:-}" = "1" ]; then
    AUTH_HEADER="X-User-Id: canary"
    echo "Mode: DEBUG (X-User-Id)"
else
    AUTH_HEADER="Authorization: Bearer $CANARY_USER_TOKEN"
    echo "Mode: PRODUCTION (Bearer token)"
fi

PASS=0
FAIL=0

run_canary() {
    local LABEL="$1" SKILL_ID="$2"
    echo ""
    echo "=== Canary: $LABEL (skill=$SKILL_ID) ==="

    # Submit task
    RUN_ID=$(curl -sf -X POST "$CANARY_API/general-tasks" \
        -H "Content-Type: application/json" -H "$AUTH_HEADER" \
        -d "{\"skill_id\": \"$SKILL_ID\", \"input_text\": \"canary test\"}" \
        | jq -r '.data.run_id')

    if [ -z "$RUN_ID" ] || [ "$RUN_ID" = "null" ]; then
        echo "  FAILED: could not submit task"
        FAIL=$((FAIL + 1))
        return 1
    fi
    echo "  run_id: $RUN_ID"

    # Poll for completion (max 3 minutes)
    for i in $(seq 1 18); do
        RESPONSE=$(curl -sf "$CANARY_API/general-tasks/$RUN_ID" -H "$AUTH_HEADER")
        STATUS=$(echo "$RESPONSE" | jq -r '.data.status')
        echo "  [$i] status: $STATUS"

        if [ "$STATUS" = "success" ]; then
            # Verify sandbox backend in trace
            BACKEND=$(echo "$RESPONSE" | jq -r '.data.agent_trace_json.sandbox_backend // "unknown"')
            echo "  sandbox_backend: $BACKEND"
            PASS=$((PASS + 1))
            return 0
        fi
        if [ "$STATUS" = "failed" ]; then
            ERROR=$(echo "$RESPONSE" | jq -r '.data.error // "unknown"')
            echo "  FAILED: $ERROR"
            FAIL=$((FAIL + 1))
            return 1
        fi
        sleep 10
    done

    echo "  TIMEOUT (3 min)"
    FAIL=$((FAIL + 1))
    return 1
}

echo ""
echo "═══════════════════════════════════════════"
echo "  Rootfs Canary Verification"
echo "═══════════════════════════════════════════"
echo "  API: $CANARY_API"

# Run 3 canary skills
run_canary "Python"  "$CANARY_PYTHON_SKILL" || true
run_canary "Node"    "$CANARY_NODE_SKILL"   || true
run_canary "Bundle"  "$CANARY_BUNDLE_SKILL" || true

echo ""
echo "═══════════════════════════════════════════"
echo "  Results: $PASS passed, $FAIL failed (of 3)"
echo "═══════════════════════════════════════════"

if [ "$FAIL" -gt 0 ]; then
    echo ""
    echo ">>> CANARY FAILED — rollback rootfs:"
    echo '    OLD_VERSION=$(cat /tmp/rootfs-old-version 2>/dev/null || echo "unknown")'
    echo '    ln -sfn /opt/$OLD_VERSION /opt/skill-runtime'
    echo '    systemctl restart backend'
    exit 1
fi

echo ""
echo "ALL CANARY PASSED — rootfs upgrade verified."
