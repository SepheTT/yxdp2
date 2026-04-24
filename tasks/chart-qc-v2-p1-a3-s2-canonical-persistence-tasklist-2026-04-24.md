# P1-A3 S2 Canonical Persistence Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S2 only.

Gate-level decision is already made:

- §4.1 canonical persistence = DB path.
- S2a DDL exists for `qc_finding`, `qc_evidence`, and `qc_finding_targets`.

S2 owns canonical DB persistence for suppressed findings:

- Persist rule-gate suppressed findings to `qc_finding`.
- Persist available evidence anchors to `qc_evidence`.
- Preserve legacy `findings` / `evidence_links` / `aggregated_findings_json` behavior.
- Keep same-run re-entry idempotent.

S2 does not own runtime evaluator hookup, aggregate bucket filtering, DDL, observability metrics, or E2E fixtures.

## 1. Upstream Constraints

S2 covers master mandate M3:

- Suppressed finding canonical source must be `qc_finding`.
- `qc_suppressed_log` is forbidden.
- `state["suppressed_findings"]`, sidecars, and `aggregated_findings_json` are not canonical.

Formal §5.2 constraints:

- Suppressed rows use `status='na'`.
- Suppressed rows use `verifier_status='suppressed'`.
- Audit reads query `qc_finding WHERE verifier_status='suppressed'`.

Inherited hard rules:

- Do not change legacy `finding_id = f"{run_id}::{short_id}"`.
- Do not change legacy `evidence_id = f"{finding_id}::{idx}"`.
- Do not flip `CHART_QC_RULE_GATE_V2` default.
- Do not create JSONL persistence in DB path.

## 2. Implementation Target

Primary file:

- `backend/app/graph/workflow.py`

Existing contract:

- `ReviewWorkflow._persist_findings(self, state: GraphState) -> None`
- Current method writes legacy `findings`, legacy `evidence_links`, and updates `review_runs.aggregated_findings_json`.

Required S2 behavior:

- Add a separate canonical suppressed persistence helper.
- Detect suppressed findings using strict boolean sentinel:
  - `_suppressed_by_rule_gate is True`
  - or `suppressed_by_rule_gate is True`
- Clear prior canonical rows for the same `review_run_id` before inserting current suppressed rows.
- Upsert a parent `qc_run` for suppressed rows using stable `qc_run_id`.
- Insert one `qc_finding` row per suppressed finding.
- Insert `qc_evidence` rows for evidence items attached to the suppressed finding.

## 3. Canonical Mapping

For each suppressed runtime finding:

- `qc_finding.qc_finding_id` = same persisted legacy namespaced finding id.
- `qc_finding.review_run_id` = `state["run_id"]`.
- `qc_finding.qc_run_id` = stable S2 parent id for this review run.
- `qc_finding.status` = `"na"`.
- `qc_finding.verifier_status` = `"suppressed"`.
- `qc_finding.suppressed_reason` = runtime `suppressed_reason`.
- `qc_finding.suppressed_by_rule_gate` = `True`.
- `qc_finding.pre_suppress_finding_type` and `suppressed_original_*` fields are copied from the runtime finding.
- `qc_finding.finding_payload` stores the full runtime finding as JSONB for audit replay.

Rule and subject fields:

- `rule_code` derives from `_checkpoint_id`, `rule_code`, `checkpoint_id`, `rule_id`, or `trigger_conditions`.
- `chart_document_id`, `chart_section_id`, and `source_file_id` derive from public or private join key fields.
- `subject_ref` prefers `chart_document_id`, then `chart_section_id`, then `source_file_id`, then the runtime finding id.

## 4. Idempotency

Same-run finalize can be re-entered.

Required approach:

- Before inserting canonical rows, delete `qc_evidence` and `qc_finding_targets` children for `qc_finding.review_run_id = state["run_id"]`.
- Then delete `qc_finding` rows for the same `review_run_id`.
- Reinsert the current suppressed set.

This is independent from legacy persistence idempotency and must not affect legacy delete/insert rules.

## 5. Non-Goals

Do not:

- Persist non-suppressed findings to `qc_finding`.
- Seed `qc_rule`.
- Project canonical rows into legacy rows.
- Read from `qc_finding`.
- Add compiler audit tabs.
- Add `rule_gate_v2_suppressed_count`.
- Add or use `state["suppressed_findings"]`.
- Add `qc_suppressed_log`.

## 6. Acceptance

Merge-gate tests:

- Synthetic sentinel fixture writes one `qc_finding` row with `status='na'` and `verifier_status='suppressed'`.
- Synthetic sentinel fixture writes evidence rows to `qc_evidence` when evidence is present.
- Same-run persistence issues canonical delete statements before canonical insert statements.
- No-sentinel fixture does not insert `qc_finding` rows, while legacy `findings` / `evidence_links` / `aggregated_findings_json` write params stay unchanged.
- SQL emitted by S2 does not contain `qc_suppressed_log` or `suppressed_findings`.

Manual command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_finding_persistence \
  tests.unit.test_phase_d_evidence_consistency -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_aggregate_suppressed_filter \
  tests.unit.test_chart_qc_rule_gate_ab_parity -v
```

## 7. Review Focus

Reviewers should check:

- Canonical writes are in a helper, separate from legacy writes.
- Legacy ID rules are untouched.
- `qc_finding.status` is forced to `na` for suppressed findings.
- `qc_finding.verifier_status` is forced to `suppressed`.
- No JSONL/sidecar canonical path is added.
- No runtime hook or aggregate filter logic leaks into S2.

## 8. Rollback

Rollback is limited to:

- Remove the canonical suppressed persistence helper and call from `workflow.py`.
- Remove `backend/tests/unit/test_qc_finding_persistence.py`.

