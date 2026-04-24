# P1-A3 S3 Runtime Hook Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S3 only.

S3 owns the runtime hookup for Chart QC rule gate v2:

- Read `get_settings().chart_qc_rule_gate_v2`.
- Read `state["qc_verifier_context"]`.
- Call `evaluate_chart_qc_rule_gate_v2(...)` from the postprocess runtime path.
- Apply returned `RuleGateVerdict` through the existing `_apply_rule_gate_verdict(...)` side-effect helper.
- Append `RuleGateVerdict.warning` dicts to `state["warnings"]`.
- Preserve blocked precedence before evaluator execution.

S3 does not own aggregate bucket filtering, canonical persistence, DDL, chart asset population, or observability counters.

## 1. Upstream Constraints

S3 covers master mandates M4 and M6:

- M4: Runtime hook must connect the evaluator to real chart QC run flow.
- M6: Warnings from missing/unknown subtype must surface through runtime warnings.

Inherited hard rules:

- Do not touch the five architecture docs.
- Do not change `_call_llm_raw_messages`.
- Do not change bypass four-condition AND semantics.
- Do not change legacy `finding_id` / `evidence_id` rules.
- Do not import `app.graph.nodes.*` from `backend/app/qc_verifier/`.
- Do not flip `CHART_QC_RULE_GATE_V2` default.

## 2. Implementation Target

Primary files:

- `backend/app/graph/nodes/finding_postprocess.py`
- `backend/app/graph/workflow.py`

Existing contracts:

- `_node_postprocess_findings(state: GraphState) -> GraphState`
- `postprocess_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]`
- `evaluate_chart_qc_rule_gate_v2(finding: dict[str, Any], *, enabled: bool, qc_verifier_context: dict[str, Any] | None = None) -> RuleGateVerdict`
- `RuleGateVerdict.warning: dict[str, Any] | None`
- `_apply_rule_gate_verdict(finding: dict[str, Any], verdict: RuleGateVerdict) -> None`

Implementation decision:

- Keep `postprocess_findings(...)` backward-compatible.
- Add a dedicated helper in `finding_postprocess.py` for Chart QC rule gate v2 runtime application.
- Call that helper from `_node_postprocess_findings(...)` after generic postprocessing.

## 3. Blocked Precedence

Default S3 decision:

- `blocked=True` findings skip `evaluate_chart_qc_rule_gate_v2`.

Reason:

- The existing SUPPRESS handler writes `blocked=False`.
- Running evaluator on a previously blocked finding could silently convert a blocked finding back into an active `status="na"` suppressed finding.

Acceptance:

- Unit test must prove `blocked=True` ER-34 + non-pathology subtype remains blocked and receives no suppressed sentinel.

## 4. Runtime Warnings

Expected warning behavior:

- `er34_subtype_context_missing` appends a warning dict to `state["warnings"]` and passes through.
- `er34_subtype_unknown_report` appends a warning dict to `state["warnings"]` and passes through.
- Pathology ER-34 passes through without warning.
- Non-pathology ER-34 suppresses without warning.

Warning rate limiting is S5/dispatch-level work and is not implemented in S3.

## 5. Non-Goals

Do not:

- Filter aggregate buckets.
- Persist suppressed findings.
- Add `rule_gate_v2_suppressed_count`.
- Change ER-34 evaluator pure decision logic.
- Change `qc_verifier/` import direction.
- Modify CI semantics.
- Modify `CHART_QC_RULE_GATE_V2` default.

## 6. Acceptance

Merge-gate tests:

- Runtime hook disabled by flag leaves ER-34 unchanged.
- Runtime hook enabled suppresses non-pathology ER-34 using `state["qc_verifier_context"]`.
- Runtime hook enabled passes pathology ER-34 through.
- Runtime hook enabled appends missing/unknown subtype warnings.
- `blocked=True` finding skips evaluator and keeps `blocked=True`.
- Existing evaluator and SUPPRESS primitive tests remain green.

Manual command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_chart_qc_er34_evaluator \
  tests.unit.test_apply_rule_gate_verdict \
  tests.unit.test_sync_surface_suppressed -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_finding_postprocess_after_extraction \
  tests.unit.test_pr1_label_gate \
  tests.unit.test_p0_p1_regressions \
  tests.unit.test_chart_qc_flag_defaults \
  tests.unit.test_chart_qc_rule_gate_ab_parity -v
```

## 7. Review Focus

Reviewers should check:

- `postprocess_findings(...)` remains callable with one positional argument.
- `_node_postprocess_findings(...)` is the only runtime node hook.
- `get_settings.cache_clear()` tests cover flag true/false.
- `state["qc_verifier_context"]` is read but not written.
- Warnings are appended as dicts, not treated as metrics.
- Blocked findings are not mutated by SUPPRESS.

## 8. Rollback

Rollback is limited to:

- Remove the Chart QC hook helper from `finding_postprocess.py`.
- Restore `_node_postprocess_findings(...)` to only call `postprocess_findings(findings)`.
- Remove `backend/tests/unit/test_chart_qc_rule_gate_runtime_hook.py`.

