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
    CHART_QC_RULE_GATE_V2="$flag" PYTHONPATH="$ROOT/backend" python3 - "$ROOT" "$OUT_DIR/$flag" "$flag" <<'PY'
from __future__ import annotations

from dataclasses import asdict
import json
import sys
from pathlib import Path

from app.qc_verifier.er34_evaluator import evaluate_chart_qc_rule_gate_v2
from app.qc_verifier.rule_gate import check_label_rewrite_policy, check_rule_applicability

root = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
enabled = sys.argv[3].lower() == "true"
fixture_dir = root / "backend" / "tests" / "fixtures" / "chart_qc"
p1a1_dir = out_dir / "p1a1_utility_probe"
p1a2_dir = out_dir / "p1a2_er34_evaluator_probe"
p1a1_dir.mkdir(parents=True, exist_ok=True)
p1a2_dir.mkdir(parents=True, exist_ok=True)


def _verdict_dict(verdict):
    return asdict(verdict)


def _fixture_subtype(payload: dict) -> str:
    expected = payload.get("expected_verdicts") or {}
    subtype = str(expected.get("document_subtype") or "").strip()
    if not subtype:
        raise SystemExit(f"fixture {payload.get('fixture_id')} missing expected_verdicts.document_subtype")
    for document in payload.get("documents") or []:
        hint = str(document.get("subtype_hint") or "").strip()
        if hint != subtype:
            raise SystemExit(
                f"fixture {payload.get('fixture_id')} subtype mismatch: documents[].subtype_hint={hint!r}, "
                f"expected_verdicts.document_subtype={subtype!r}"
            )
    return subtype


for path in sorted(fixture_dir.glob("*.json")):
    payload = json.loads(path.read_text(encoding="utf-8"))
    fixture_id = payload.get("fixture_id") or path.stem
    subtype = _fixture_subtype(payload)
    p1a1_sample = {
        "fixture_id": payload.get("fixture_id") or path.stem,
        "expected_verdicts": payload.get("expected_verdicts", []),
        "label_probe": _verdict_dict(check_label_rewrite_policy(
            {"finding_type": "issue", "risk_level": "high", "reasoning_path": "方案合理，Hb稳定。"}
        )),
        "semantic_probe": _verdict_dict(check_rule_applicability(
            {
                "finding_type": "needs_plan",
                "reasoning_path": "判定不合理，必须停用。",
                "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
            }
        )),
    }
    er34_finding = {
        "finding_id": f"{fixture_id}-er34",
        "_checkpoint_id": "ER-34",
        "_document_subtype": subtype,
        "trigger_conditions": [{"checkpoint_id": "ER-34"}],
    }
    no_context_finding = {
        "finding_id": f"{fixture_id}-er34-no-context",
        "_checkpoint_id": "ER-34",
        "trigger_conditions": [{"checkpoint_id": "ER-34"}],
    }
    p1a2_sample = {
        "fixture_id": fixture_id,
        "enabled": enabled,
        "synthetic_context": True,
        "document_subtype": subtype,
        "er34_probe": _verdict_dict(
            evaluate_chart_qc_rule_gate_v2(er34_finding, enabled=enabled)
        ),
        "no_context_probe": _verdict_dict(
            evaluate_chart_qc_rule_gate_v2(no_context_finding, enabled=enabled)
        ),
    }
    (p1a1_dir / f"{path.stem}.json").write_text(
        json.dumps(p1a1_sample, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    (p1a2_dir / f"{path.stem}.json").write_text(
        json.dumps(p1a2_sample, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
PY
  done
  diff -r "$OUT_DIR/false/p1a1_utility_probe" "$OUT_DIR/true/p1a1_utility_probe"
  PYTHONPATH="$ROOT/backend" python3 - "$OUT_DIR" <<'PY'
from __future__ import annotations

import json
import sys
from pathlib import Path

out_dir = Path(sys.argv[1])
expected_true_actions = {
    "true_pathology": ("pass_through", None, "er34_applicable"),
    "urinalysis": ("suppress", "er34_subtype_not_applicable", "er34_hard_gate_fail"),
    "ct_chest": ("suppress", "er34_subtype_not_applicable", "er34_hard_gate_fail"),
    "ecg": ("suppress", "er34_subtype_not_applicable", "er34_hard_gate_fail"),
    "cbc": ("suppress", "er34_subtype_not_applicable", "er34_hard_gate_fail"),
}


def load(flag: str, fixture: str) -> dict:
    path = out_dir / flag / "p1a2_er34_evaluator_probe" / f"{fixture}.json"
    return json.loads(path.read_text(encoding="utf-8"))


for fixture, (expected_action, expected_reason, expected_cause) in expected_true_actions.items():
    false_payload = load("false", fixture)
    false_verdict = false_payload["er34_probe"]
    if false_verdict["action"] != "pass_through":
        raise SystemExit(f"{fixture}: false path expected pass_through, got {false_verdict}")

    true_payload = load("true", fixture)
    true_verdict = true_payload["er34_probe"]
    if true_verdict["action"] != expected_action:
        raise SystemExit(f"{fixture}: true path expected action {expected_action}, got {true_verdict}")
    if true_verdict.get("suppressed_reason") != expected_reason:
        raise SystemExit(f"{fixture}: true path expected suppressed_reason {expected_reason}, got {true_verdict}")
    if true_verdict.get("cause") != expected_cause:
        raise SystemExit(f"{fixture}: true path expected cause {expected_cause}, got {true_verdict}")

    no_context = true_payload["no_context_probe"]
    if no_context["action"] != "pass_through":
        raise SystemExit(f"{fixture}: no-context true path expected pass_through, got {no_context}")
    warning = no_context.get("warning") or {}
    if no_context.get("cause") != "er34_subtype_context_missing" or warning.get("type") != "er34_subtype_context_missing":
        raise SystemExit(f"{fixture}: no-context true path expected context-missing warning, got {no_context}")
PY
  (cd "$ROOT/backend" && PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_rule_gate_ab_parity -v)
  exit 0
fi

if [[ "$MODE" == "replay" ]]; then
  if [[ ! -d "$TRACE_DIR" ]] || [[ -z "$(find "$TRACE_DIR" -name '*.json' -print -quit 2>/dev/null)" ]]; then
    echo "missing replay traces in $TRACE_DIR; skipping replay-only micro regression" >&2
    exit 0
  fi
fi

for fixture in "${FIXTURES[@]}"; do
  echo "fixture=$fixture mode=$MODE"
done
