# P1-A3 S5 Observability Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S5 only.

S5 owns per-run observability for Chart QC rule gate v2:

- Record `rule_gate_v2_suppressed_count`.
- Store the count in `state["metrics"]`.
- Emit a workflow log line with the same count.

S5 does not own runtime suppression, aggregate filtering, canonical persistence, or warning rate limiting.

## 1. Upstream Constraints

S5 covers master mandate M7:

- A real run must expose whether rule gate v2 suppressed anything.

Inherited constraints:

- Metrics are observability only.
- Metrics are not canonical persistence.
- `qc_finding` remains canonical for suppressed rows in DB path.
- Warnings remain `state["warnings"]`; warnings are not metrics.

## 2. Implementation Target

Primary files:

- `backend/app/graph/workflow.py`
- `backend/app/graph/state.py`

Decision:

- No existing graph-level `state["metrics"]` convention was found.
- S5 establishes `state["metrics"]` as a per-run dict.
- `rule_gate_v2_suppressed_count` is per-run, not cumulative.

## 3. Count Semantics

Count strict boolean sentinels:

- `_suppressed_by_rule_gate is True`
- or `suppressed_by_rule_gate is True`

Do not count:

- truthy strings
- warnings
- unknown subtype pass-through
- missing subtype pass-through
- blocked findings skipped by S3

## 4. Non-Goals

Do not:

- Add persistent metrics tables.
- Add Redis/cumulative counters.
- Rate-limit warnings.
- Change S3 warning payloads.
- Read from or write to `qc_finding`.
- Treat `state["metrics"]` as canonical.

## 5. Acceptance

Merge-gate tests:

- 0 suppressed findings records `rule_gate_v2_suppressed_count=0`.
- 1 suppressed finding records `rule_gate_v2_suppressed_count=1`.
- Multiple suppressed findings records the correct count.
- Existing `state["metrics"]` keys are preserved.
- Metric log line includes `rule_gate_v2_suppressed_count`.

Manual command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_qc_rule_gate_observability \
  tests.unit.test_chart_qc_rule_gate_runtime_hook -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_finding_persistence \
  tests.unit.test_aggregate_suppressed_filter \
  tests.unit.test_chart_qc_rule_gate_ab_parity -v
```

## 6. Review Focus

Reviewers should check:

- Count is strict boolean.
- Metrics are per-run.
- Existing metrics keys are preserved.
- Warnings are not counted as suppressed.
- No canonical source semantics are assigned to metrics.

## 7. Rollback

Rollback is limited to:

- Remove the metric field from `GraphState`.
- Remove the workflow metric helper and call.
- Remove `backend/tests/unit/test_chart_qc_rule_gate_observability.py`.

