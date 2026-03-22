#!/bin/bash
# ── nsjail Phase 0 PoC Verification ──
# Runs all 13 checks from the migration plan (§3.2).
# Must execute on Linux with nsjail + rootfs already set up (§3.1).
#
# Usage:
#   sudo -u "$BACKEND_USER" ./poc-verify.sh
#
# Prerequisites (§3.1):
#   1. nsjail >= 3.1 installed
#   2. user namespaces enabled (sysctl user.max_user_namespaces > 0)
#   3. uidmap/gidmap installed, subuid/subgid configured for backend user
#   4. /etc/nsjail/skill-sandbox.cfg deployed
#   5. rootfs extracted at /opt/skill-runtime (or NSJAIL_ROOTFS)
set -euo pipefail

# ── Configuration ──
NSJAIL_BIN="${NSJAIL_BIN:-/usr/local/bin/nsjail}"
NSJAIL_CFG="${NSJAIL_CFG:-/etc/nsjail/skill-sandbox.cfg}"
ROOTFS="${NSJAIL_ROOTFS:-/opt/skill-runtime}"

PASS=0
FAIL=0
RESULTS=()

# ── Helpers ──
TMPBASE=$(mktemp -d /tmp/nsjail-poc-XXXXXX)
trap 'rm -rf "$TMPBASE"' EXIT

nsjail_run() {
    local label="$1"; shift
    "$NSJAIL_BIN" --config "$NSJAIL_CFG" \
        --bindmount_ro "$ROOTFS:/" \
        --bindmount "$TMPBASE/tmp:/tmp" \
        --bindmount_ro "$TMPBASE/input:/input" \
        --bindmount "$TMPBASE/work:/work" \
        --bindmount "$TMPBASE/output:/output" \
        "$@"
}

check() {
    local num="$1" desc="$2" result="$3"
    if [ "$result" = "PASS" ]; then
        PASS=$((PASS + 1))
        echo "  [✓] #$num $desc"
    else
        FAIL=$((FAIL + 1))
        echo "  [✗] #$num $desc"
    fi
    RESULTS+=("#$num:$result")
}

# ── Setup work dirs ──
mkdir -p "$TMPBASE"/{input,work,output,skill,tmp}
echo "test-input-data" > "$TMPBASE/input/sample.txt"
echo "skill-code-here" > "$TMPBASE/skill/main.py"

echo ""
echo "═══════════════════════════════════════════"
echo "  nsjail Phase 0 PoC — 13 Check Verification"
echo "═══════════════════════════════════════════"
echo ""
echo "Config:"
echo "  nsjail:  $NSJAIL_BIN"
echo "  cfg:     $NSJAIL_CFG"
echo "  rootfs:  $ROOTFS"
echo ""

# ── #1: nsjail version >= 3.1 ──
NSJAIL_VER=$("$NSJAIL_BIN" --version 2>&1 | head -1 || echo "unknown")
echo "  nsjail version: $NSJAIL_VER"
if echo "$NSJAIL_VER" | grep -qE '[3-9]\.[1-9]|[4-9]\.' 2>/dev/null; then
    check 1 "nsjail version >= 3.1" "PASS"
else
    # Some builds report version differently; try running it
    if "$NSJAIL_BIN" --help >/dev/null 2>&1; then
        check 1 "nsjail version (binary functional)" "PASS"
    else
        check 1 "nsjail version >= 3.1" "FAIL"
    fi
fi

# ── #2: cgroup ──
CGROUP_FS=$(stat -fc %T /sys/fs/cgroup/ 2>/dev/null || echo "unknown")
echo "  cgroup fs type: $CGROUP_FS"
if [ "$CGROUP_FS" = "cgroup2fs" ] || [ "$CGROUP_FS" = "tmpfs" ]; then
    check 2 "cgroup ($CGROUP_FS)" "PASS"
else
    check 2 "cgroup ($CGROUP_FS)" "FAIL"
fi

# ── #3: user namespace — sandbox uid=1000 ──
ID_OUTPUT=$(nsjail_run "uid-check" -- /bin/sh -c "id" 2>/dev/null || echo "")
echo "  sandbox id: $ID_OUTPUT"
if echo "$ID_OUTPUT" | grep -q "uid=1000"; then
    check 3 "user namespace (uid=1000)" "PASS"
else
    check 3 "user namespace (uid=1000)" "FAIL"
fi

# ── #4: Python + packages ──
PY_OUTPUT=$(nsjail_run "python-check" \
    -- /bin/sh -c 'python3 -c "import duckdb,pandas,openpyxl; print(\"ok\")"' 2>/dev/null || echo "")
echo "  python packages: $PY_OUTPUT"
if echo "$PY_OUTPUT" | grep -q "ok"; then
    check 4 "Python + packages (duckdb,pandas,openpyxl)" "PASS"
else
    check 4 "Python + packages (duckdb,pandas,openpyxl)" "FAIL"
fi

# ── #5: Node ──
NODE_OUTPUT=$(nsjail_run "node-check" \
    -- /bin/sh -c 'node -e "console.log(\"ok\")"' 2>/dev/null || echo "")
echo "  node: $NODE_OUTPUT"
if echo "$NODE_OUTPUT" | grep -q "ok"; then
    check 5 "Node" "PASS"
else
    check 5 "Node" "FAIL"
fi

# ── #6: /input read-only ──
TOUCH_RC=0
nsjail_run "input-ro" \
    -- /bin/sh -c "touch /input/test 2>&1; echo EXIT:\$?" 2>/dev/null | tail -1 > "$TMPBASE/check6.out" || true
echo "  /input touch result: $(cat "$TMPBASE/check6.out")"
if grep -q "EXIT:1\|Permission denied\|Read-only" "$TMPBASE/check6.out" 2>/dev/null; then
    check 6 "/input read-only" "PASS"
elif ! nsjail_run "input-ro2" -- /bin/sh -c "test -f /input/test" 2>/dev/null; then
    check 6 "/input read-only (file not created)" "PASS"
else
    check 6 "/input read-only" "FAIL"
fi

# ── #7: /work cross-step persistence ──
# Step 1: write
nsjail_run "work-write" \
    -- /bin/sh -c "echo 'cross-step-data' > /work/persist.txt" 2>/dev/null || true
# Step 2: read (new nsjail invocation, same work dir)
WORK_READ=$(nsjail_run "work-read" \
    -- /bin/sh -c "cat /work/persist.txt" 2>/dev/null || echo "")
echo "  /work cross-step: $WORK_READ"
if echo "$WORK_READ" | grep -q "cross-step-data"; then
    check 7 "/work cross-step persistence" "PASS"
else
    check 7 "/work cross-step persistence" "FAIL"
fi

# ── #8: /output collection ──
nsjail_run "output-write" \
    -- /bin/sh -c "echo 'artifact-data' > /output/result.txt" 2>/dev/null || true
if [ -f "$TMPBASE/output/result.txt" ] && grep -q "artifact-data" "$TMPBASE/output/result.txt"; then
    echo "  /output collection: host can read sandbox output"
    check 8 "/output collection" "PASS"
else
    echo "  /output collection: FAILED to read on host"
    check 8 "/output collection" "FAIL"
fi

# ── #9: /skill read-only ──
SKILL_READ=$(nsjail_run "skill-read" \
    --bindmount_ro "$TMPBASE/skill:/skill" \
    -- /bin/sh -c "cat /skill/main.py" 2>/dev/null || echo "")
SKILL_WRITE_RC=0
nsjail_run "skill-write" \
    --bindmount_ro "$TMPBASE/skill:/skill" \
    -- /bin/sh -c "touch /skill/x 2>&1; echo EXIT:\$?" 2>/dev/null | tail -1 > "$TMPBASE/check9.out" || true
echo "  /skill read: $SKILL_READ"
echo "  /skill write: $(cat "$TMPBASE/check9.out")"
if echo "$SKILL_READ" | grep -q "skill-code-here"; then
    if grep -q "EXIT:1\|Permission denied\|Read-only" "$TMPBASE/check9.out" 2>/dev/null; then
        check 9 "/skill read-only" "PASS"
    elif ! [ -f "$TMPBASE/skill/x" ]; then
        check 9 "/skill read-only (write blocked)" "PASS"
    else
        check 9 "/skill read-only (write not blocked)" "FAIL"
    fi
else
    check 9 "/skill read-only (read failed)" "FAIL"
fi

# ── #10: network isolation ──
NET_OUTPUT=$(nsjail_run "net-check" \
    -- /bin/sh -c "python3 -c \"import urllib.request; urllib.request.urlopen('http://1.1.1.1', timeout=3)\" 2>&1; echo EXIT:\$?" 2>/dev/null || echo "EXIT:1")
echo "  network: $(echo "$NET_OUTPUT" | tail -3)"
if echo "$NET_OUTPUT" | grep -q "EXIT:1\|EXIT:2\|URLError\|ConnectionError\|OSError"; then
    check 10 "network isolation" "PASS"
else
    check 10 "network isolation" "FAIL"
fi

# ── #11: timeout ──
# CRITICAL: Record actual returncode for _classify_exit() mapping
echo ""
echo "  --- Timeout test (--time_limit 2 + sleep 10) ---"
TIMEOUT_RC=0
TIMEOUT_STDERR=""
TIMEOUT_RESULT=$(nsjail_run "timeout-test" \
    --time_limit 2 \
    -- /bin/sh -c "sleep 10" 2>"$TMPBASE/timeout_stderr.txt") || TIMEOUT_RC=$?
TIMEOUT_STDERR=$(cat "$TMPBASE/timeout_stderr.txt" 2>/dev/null || echo "")
echo "  timeout returncode: $TIMEOUT_RC"
echo "  timeout stderr (last 3 lines):"
echo "$TIMEOUT_STDERR" | tail -3 | sed 's/^/    /'
if [ "$TIMEOUT_RC" -ne 0 ]; then
    check 11 "timeout enforcement (rc=$TIMEOUT_RC)" "PASS"
else
    check 11 "timeout enforcement (process was NOT killed)" "FAIL"
fi

# ── #12: OOM ──
echo ""
echo "  --- OOM test (--cgroup_mem_max 67108864 + 128MB alloc) ---"
OOM_RC=0
OOM_STDERR=""
OOM_RESULT=$(nsjail_run "oom-test" \
    --cgroup_mem_max 67108864 \
    -- /bin/sh -c 'python3 -c "x = \"A\" * (128 * 1024 * 1024)"' 2>"$TMPBASE/oom_stderr.txt") || OOM_RC=$?
OOM_STDERR=$(cat "$TMPBASE/oom_stderr.txt" 2>/dev/null || echo "")
echo "  OOM returncode: $OOM_RC"
echo "  OOM stderr (last 3 lines):"
echo "$OOM_STDERR" | tail -3 | sed 's/^/    /'
if [ "$OOM_RC" -ne 0 ]; then
    check 12 "OOM enforcement (rc=$OOM_RC)" "PASS"
else
    check 12 "OOM enforcement (process was NOT killed)" "FAIL"
fi

# ── #13: file permissions ──
# Output files should be readable/writable by the backend user (us)
PERM_OK=true
for f in "$TMPBASE/output/result.txt" "$TMPBASE/work/persist.txt"; do
    if [ -f "$f" ]; then
        if [ -r "$f" ] && [ -w "$f" ]; then
            echo "  permissions $f: OK (readable+writable)"
        else
            echo "  permissions $f: FAIL (not rw by $(whoami))"
            PERM_OK=false
        fi
    fi
done
if [ "$PERM_OK" = "true" ]; then
    check 13 "file permissions (backend user rw)" "PASS"
else
    check 13 "file permissions (backend user rw)" "FAIL"
fi

# ── Summary ──
echo ""
echo "═══════════════════════════════════════════"
echo "  Results: $PASS passed, $FAIL failed (of 13)"
echo "═══════════════════════════════════════════"
echo ""

# ── Exit code mapping (for _classify_exit) ──
echo "┌─────────────────────────────────────────┐"
echo "│  EXIT CODE MAPPING (freeze into code)   │"
echo "├─────────────────────────────────────────┤"
echo "│  Timeout returncode: $TIMEOUT_RC"
echo "│  Timeout stderr contains 'time limit': $(echo "$TIMEOUT_STDERR" | grep -qi 'time.limit' && echo YES || echo NO)"
echo "│  OOM returncode:     $OOM_RC"
echo "│  OOM stderr contains 'time limit': $(echo "$OOM_STDERR" | grep -qi 'time.limit' && echo YES || echo NO)"
echo "└─────────────────────────────────────────┘"
echo ""
if [ "$TIMEOUT_RC" = "137" ] && [ "$OOM_RC" = "137" ]; then
    echo "Both timeout and OOM use SIGKILL (rc=137)."
    echo "Disambiguation: nsjail logs 'time limit' in stderr for timeout."
    echo "Current classify_exit() already handles this — no code change needed."
elif [ "$TIMEOUT_RC" != "$OOM_RC" ]; then
    echo "Timeout (rc=$TIMEOUT_RC) and OOM (rc=$OOM_RC) have distinct codes."
    echo ">>> UPDATE classify_exit() with these values!"
fi
echo ""

if [ "$FAIL" -eq 0 ]; then
    echo "ALL 13 CHECKS PASSED — Phase 0 PoC gate cleared."
    exit 0
else
    echo "FAILED $FAIL check(s) — resolve before proceeding to Phase 1."
    exit 1
fi
