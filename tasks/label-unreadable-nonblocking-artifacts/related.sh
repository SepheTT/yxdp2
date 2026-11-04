#!/usr/bin/env bash
# Same selection as the supplied safe_merge related.sh, on this worktree/test DB.
set -uo pipefail
W=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-labelnb
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
cd "$W"
DB=labelnb_related_test
MODS=$( { git diff --name-only origin/main -- backend/app; git ls-files --others --exclude-standard backend/app; } | grep '\.py$' | xargs -I{} basename {} .py | grep -v '^__init__$' | sort -u)
RELTESTS=""
for m in $MODS; do RELTESTS="$RELTESTS $(grep -lw "$m" backend/tests/unit/test_*.py 2>/dev/null || true)"; done
RELTESTS="$RELTESTS $( { git diff --name-only --diff-filter=d origin/main -- 'backend/tests/unit/test_*.py'; git ls-files --others --exclude-standard 'backend/tests/unit/test_*.py'; } )"
for f in $(git diff --name-only --diff-filter=d origin/main -- backend/app | grep -v '\.py$' || true); do b=$(basename "$f"); RELTESTS="$RELTESTS $(grep -lF "${b%.*}" backend/tests/unit/test_*.py 2>/dev/null || true)"; done
RELTESTS=$(echo $RELTESTS | tr ' ' '\n' | grep . | sort -u | sed 's#\.py$##; s#/#.#g' | tr '\n' ' ')
echo "modules: $(echo $RELTESTS | wc -w)"
env -u PRP_REAL_EVIDENCE_DIR -u PRP_REPO_FIXTURES_DIR TEST_PG_DSN="postgresql://postgres:postgres@127.0.0.1:5432/$DB" AGENT_RUNTIME_TEST_PG_DSN="postgresql://postgres:postgres@127.0.0.1:5432/$DB" PYTHONPATH="$W/backend:$W:$W/scripts" PYTHONPYCACHEPREFIX=/tmp/labelnb-related-pycache "$PYTHON_BIN" -m unittest -v $RELTESTS
