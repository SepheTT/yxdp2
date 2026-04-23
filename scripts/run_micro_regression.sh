#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIXTURE_DIR="$ROOT/backend/tests/fixtures/chart_qc"
FIXTURES=(urinalysis ct_chest ecg cbc true_pathology)
MODE="${QC_LLM_MODE:-replay}"
TRACE_DIR="${QC_LLM_TRACE_DIR:-storage/llm_traces/}"

if [[ ! "$TRACE_DIR" = /* ]]; then
  TRACE_DIR="$ROOT/$TRACE_DIR"
fi

if [[ "${1:-}" == "--list" ]]; then
  printf '%s\n' "${FIXTURES[@]}"
  exit 0
fi

for fixture in "${FIXTURES[@]}"; do
  if [[ ! -f "$FIXTURE_DIR/$fixture.json" ]]; then
    echo "missing fixture: $fixture" >&2
    exit 1
  fi
done

if [[ "$MODE" == "replay" ]]; then
  if [[ ! -d "$TRACE_DIR" ]] || [[ -z "$(find "$TRACE_DIR" -name '*.json' -print -quit 2>/dev/null)" ]]; then
    echo "missing replay traces in $TRACE_DIR" >&2
    exit 1
  fi
fi

for fixture in "${FIXTURES[@]}"; do
  echo "fixture=$fixture mode=$MODE"
done
