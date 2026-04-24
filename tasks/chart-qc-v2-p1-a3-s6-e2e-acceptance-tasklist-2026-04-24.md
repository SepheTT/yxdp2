# P1-A3 S6 E2E Acceptance Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S6 only.

S6 owns the P1-A3 end-to-end acceptance slice:

- Explicit chart QC fixture subtype.
- Runtime hook.
- Aggregate bucket filter.
- DB-path canonical persistence SQL.
- Observability count.

S6 does not expand scope into full LLM/worker/database environment tests.

## 1. Upstream Constraints

S6 covers master mandate M8:

- `CHART_QC_RULE_GATE_V2=true` suppresses non-pathology ER-34.
- Pathology ER-34 passes through.
- Suppressed findings are excluded from aggregate report buckets.
- Suppressed findings are auditable through DB-path canonical persistence.

Inherited constraints:

- Use explicit subtype fixtures; do not rely on production cases that may resolve to `unknown_report`.
- DB path is selected; JSONL path is not implemented.
- Chart asset canonical is DB-only; JsonStore is not wired.
- CI `continue-on-error` semantics are not changed.

## 2. Acceptance Shape

S6 test shape:

1. Load fixture from `backend/tests/fixtures/chart_qc`.
2. Read `expected_verdicts.document_subtype` as explicit subtype.
3. Build synthetic ER-34 platform finding with stable join keys.
4. Run `_node_postprocess_findings`.
5. Run `aggregate_findings`.
6. Run `ReviewWorkflow._persist_findings` with mocked DB `execute`.

This is intentionally narrower than a live worker run but exercises the real P1-A3 runtime pieces in sequence.

## 3. Required Assertions

Non-pathology fixture (`cbc`, `lab_report`):

- Runtime finding has `verifier_status="suppressed"`.
- Runtime metric `rule_gate_v2_suppressed_count == 1`.
- Aggregate `report_sections` and `aggregated_findings` do not contain the finding.
- Persistence emits `INSERT INTO qc_finding`.
- Canonical row params include `status='na'` and `verifier_status='suppressed'`.

Pathology fixture (`true_pathology`, `pathology_report`):

- Runtime finding does not get suppressed sentinels.
- Runtime metric `rule_gate_v2_suppressed_count == 0`.
- Aggregate `issue` bucket contains the finding.
- Persistence does not emit `INSERT INTO qc_finding`.

## 4. Non-Goals

Do not:

- Start Redis/arq workers.
- Call live LLMs.
- Require real PostgreSQL for this acceptance slice.
- Add new catalog A/B behavior.
- Change CI workflow files.
- Wire JsonStore.

## 5. Acceptance Command

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_qc_p1a3_e2e_acceptance -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_document_subtype_classifier \
  tests.unit.test_chart_asset_populator \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_aggregate_suppressed_filter \
  tests.unit.test_qc_finding_persistence \
  tests.unit.test_chart_qc_rule_gate_observability -v
```

Micro-regression:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3
bash scripts/run_micro_regression.sh --mode=ab
```

## 6. Review Focus

Reviewers should check:

- Fixture subtype is explicit and not inferred from `subtype_hint` inside classifier code.
- Non-pathology and pathology branches both run the same helper path.
- Aggregate filter is verified after runtime hook, not with a hand-built sentinel only.
- DB-path assertion checks `qc_finding`, not JSONL or sidecar.

## 7. Rollback

Rollback is limited to:

- Remove `backend/tests/unit/test_chart_qc_p1a3_e2e_acceptance.py`.

