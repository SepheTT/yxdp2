#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIXTURE_DIR="$ROOT/backend/tests/fixtures/chart_qc"
FIXTURES=(urinalysis ct_chest ecg cbc true_pathology)
MODE="${QC_LLM_MODE:-replay}"
TRACE_DIR="${QC_LLM_TRACE_DIR:-storage/llm_traces/}"
RUN_MODE="micro"

if [[ ! "$TRACE_DIR" = /* ]]; then
  TRACE_DIR="$ROOT/$TRACE_DIR"
fi

for arg in "$@"; do
  case "$arg" in
    --list)
      printf '%s\n' "${FIXTURES[@]}"
      exit 0
      ;;
    --mode=ab)
      RUN_MODE="ab"
      ;;
    --mode=micro)
      RUN_MODE="micro"
      ;;
    *)
      echo "unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

for fixture in "${FIXTURES[@]}"; do
  if [[ ! -f "$FIXTURE_DIR/$fixture.json" ]]; then
    echo "missing fixture: $fixture" >&2
    exit 1
  fi
done

if [[ "$RUN_MODE" == "ab" ]]; then
  OUT_DIR="$ROOT/storage/qc_rule_gate_ab"
  rm -rf "$OUT_DIR/false" "$OUT_DIR/true"
  mkdir -p "$OUT_DIR/false" "$OUT_DIR/true"
  for flag in false true; do
    CHART_QC_RULE_GATE_V2="$flag" PYTHONPATH="$ROOT/backend" python3 - "$ROOT" "$OUT_DIR/$flag" <<'PY'
from __future__ import annotations

import json
import sys
from pathlib import Path

from app.qc_verifier.rule_gate import check_label_rewrite_policy, check_rule_applicability

root = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
fixture_dir = root / "backend" / "tests" / "fixtures" / "chart_qc"
for path in sorted(fixture_dir.glob("*.json")):
    payload = json.loads(path.read_text(encoding="utf-8"))
    sample = {
        "fixture_id": payload.get("fixture_id") or path.stem,
        "expected_verdicts": payload.get("expected_verdicts", []),
        "label_probe": check_label_rewrite_policy(
            {"finding_type": "issue", "risk_level": "high", "reasoning_path": "方案合理，Hb稳定。"}
        ).__dict__,
        "semantic_probe": check_rule_applicability(
            {
                "finding_type": "needs_plan",
                "reasoning_path": "判定不合理，必须停用。",
                "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
            }
        ).__dict__,
    }
    (out_dir / f"{path.stem}.json").write_text(
        json.dumps(sample, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
PY
  done
  diff -r "$OUT_DIR/false" "$OUT_DIR/true"
  PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH="$ROOT/backend" python3 -m unittest backend.tests.unit.test_chart_qc_rule_gate_ab_parity -v
  exit 0
fi

if [[ "$MODE" == "replay" ]]; then
  if [[ ! -d "$TRACE_DIR" ]] || [[ -z "$(find "$TRACE_DIR" -name '*.json' -print -quit 2>/dev/null)" ]]; then
    echo "missing replay traces in $TRACE_DIR" >&2
    exit 1
  fi
fi

for fixture in "${FIXTURES[@]}"; do
  echo "fixture=$fixture mode=$MODE"
done
