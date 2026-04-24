# P1-A3 S4 Aggregate Bucket Filter Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S4 only.

S4 owns the aggregate/report-bucket filter for rule-gate suppressed findings:

- Filter findings with `_suppressed_by_rule_gate=True` or `suppressed_by_rule_gate=True` before they enter any doctor-facing aggregate bucket.
- Preserve the raw `state["findings"]` list for S2 canonical persistence and S5 observability.
- Keep behavior no-op for findings without a suppress sentinel, independent of `CHART_QC_RULE_GATE_V2`.

S4 does not own runtime evaluator hookup, canonical persistence, DDL, chart asset population, or observability metrics.

## 1. Upstream Constraints

From the P1-A3 master todolist, S4 covers mandate M5:

> Aggregate bucket filter: `aggregate_findings` must exclude suppressed findings from `issue` / `needs_plan` / `ok` / `insufficient` buckets.

Inherited hard rules:

- Do not touch the five architecture docs.
- Do not change `_call_llm_raw_messages`.
- Do not change bypass four-condition AND semantics.
- Do not change legacy `finding_id` / `evidence_id` rules.
- Do not import `app.graph.nodes.*` from `backend/app/qc_verifier/`.
- Do not flip `CHART_QC_RULE_GATE_V2` default.

## 2. Implementation Target

Primary file:

- `backend/app/graph/nodes/aggregate_findings.py`

Current contract to preserve:

- `aggregate_findings(state: GraphState) -> GraphState`
- `state["findings"]` remains the raw findings list.
- `state["report_sections"]` remains the four report buckets: `issue`, `needs_plan`, `insufficient`, `ok`.
- `state["aggregated_findings"]` is derived from report buckets after validation.

Required behavior:

- Add a local predicate for rule-gate suppression.
- The predicate must only treat literal boolean `True` as suppressed.
- The predicate must check both `_suppressed_by_rule_gate` and `suppressed_by_rule_gate`.
- The filter must run before the Step 1 `finding_type` bucket dispatch.

Critical red line:

- SUPPRESS preserves the original `finding_type`; therefore S4 must not rely on `finding_type` to identify suppressed findings. A suppressed ER-34 can still look like `finding_type="issue"`.

## 3. Non-Goals

Do not:

- Call `evaluate_chart_qc_rule_gate_v2`.
- Read `get_settings().chart_qc_rule_gate_v2`.
- Add persistence to `qc_finding` or JSONL.
- Add `rule_gate_v2_suppressed_count`.
- Remove suppressed findings from raw `state["findings"]`.
- Treat truthy strings like `"true"` as suppression.
- Change aggregate evidence-gate semantics for non-suppressed findings.

## 4. Acceptance

Merge-gate tests:

- New aggregate suppressed filter tests verify `_suppressed_by_rule_gate=True` is excluded from all report buckets and from `aggregated_findings`.
- New aggregate suppressed filter tests verify `suppressed_by_rule_gate=True` is also excluded.
- New aggregate suppressed filter tests verify suppression is independent of `finding_type` across `issue`, `needs_plan`, `insufficient`, and `ok`.
- New flag-agnostic regression verifies findings with no sentinel remain in their original buckets.
- New strictness regression verifies non-boolean truthy sentinel values are not suppressed.
- Existing verifier-field schema tests remain green.

Manual command:

```bash
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_aggregate_suppressed_filter \
  tests.unit.test_aggregated_finding_item_verifier_fields \
  tests.unit.test_sync_surface_suppressed -v
```

Regression command:

```bash
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_evidence_validity \
  tests.unit.test_phase_d_evidence_consistency \
  tests.unit.test_chart_qc_rule_gate_ab_parity -v
```

Micro-regression:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3
bash scripts/run_micro_regression.sh --mode=ab
```

## 5. Review Focus

Reviewers should check:

- The filter executes before any bucket mutation or evidence-gate downgrade.
- `state["findings"]` still contains suppressed raw findings.
- No-sentinel findings are untouched.
- The check is strict boolean `is True`.
- No S3/S5/S2 behavior leaked into S4.

## 6. Rollback

Rollback is limited to:

- Remove the local suppress predicate and Step 1 skip in `aggregate_findings.py`.
- Remove `backend/tests/unit/test_aggregate_suppressed_filter.py`.
