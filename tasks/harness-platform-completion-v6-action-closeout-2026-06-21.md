# Harness Platform Completion v6 Action Closeout

Date: 2026-06-21

## Summary

This follow-up executed the two evidence-gathering actions from the v6 plan instead of adding another harness framework:

1. `chart_qc_0519` end-to-end smoke through the existing clinical method path.
2. Yibao fixture / bundled `rule_export.db` alignment so the required deterministic scripts no longer have to operate on a guaranteed-empty match set.

No Required-check productization, weak-model certification framework, PHI/case-facts evidence, ECL retirement, or new skill-authoring generator was added.

## A0: Clinical Method Path Smoke

Smoke artifact:

- JSON: `tasks/chart-qc-0519-e2e-smoke-2026-06-21.json`
- Markdown: `tasks/chart-qc-0519-e2e-smoke-2026-06-21.md`

Observed facts:

- Skill: `chart_qc_0519` / `病历质控0519`
- Runtime adapter: `clinical_case`
- Launch contract: `mode=job`, `result_surface=review_detail`, `runner_scope=case`, `requires_upload=true`, `accepts_file_types=["pdf"]`
- Input: synthetic 5-page PDF generated from `backend/tests/fixtures/chart_qc/new3_shandong/cases/shared_full_inpatient_synthetic_v1.txt`
- Run id: `910507f6-cf47-49f6-947a-9d8542f823f4`
- Case id: `6873ffc7-39c4-4675-b197-f5f0c34a1201`
- Status: `success`
- Final outcome: `insufficient_info`
- QC run status: `succeeded`
- Execution path: `v2_declarative`
- Persisted events: `150`
- Runtime diagnostics: `0`
- Segment diagnostics: `0`
- Verdict: `pass`

Important caveat:

- The run proves that the existing clinical method path can execute a real `chart_qc_0519` smoke on synthetic data.
- The run does not prove that the method produced substantive chart-QC findings on the synthetic case. The captured `final_outcome` is `insufficient_info`.
- It does not prove weak-model execution quality. The run manifest fallback field is `qc_run.model_name=MiniMax-M2.7`, but the actual `llm_call_audit` rows for this run used `qwen3.6-27b` for `extract_segment_facts` and `run_reasoning_units`.
- It does not make clinical method the default for every future medical skill. It is evidence that the path is real enough to consider before re-building case context inside harness.

## B: Yibao Rule Alignment

Problem being closed:

- The previous Yibao smoke showed the agent ran the required scripts, but the synthetic ENC used there did not align with the bundled production-like `rule_export.db`.
- As a result:
  - `match_rules.py matched=0`
  - `evaluate_deterministic.py items=0`
  - `collect_evidence.py items=0 appeal=0`
- That was not a Required-check failure. The work was not skipped; the fixture could not match the bundled rule database.

Change:

- Added a synthetic ENC builder in `backend/tests/skill_templates/yibao_audit/fixtures.py` whose item codes intentionally match `backend/app/data/skill_templates/yibao_appeal/references/rule_export.db`.
- Added `backend/tests/skill_templates/yibao_audit/test_rule_export_aligned_fixture.py`.

The new fixture uses:

- `011102030020000` / `住院诊查费（临床药学）`
  - Bundled rule: `一天内重复收费`
  - Synthetic fee lines: two same-day charges, triggering the daily limit rule

Focused result:

```text
test_bundled_rule_export_matches_and_collects_evidence ... ok
match_rules.py matched=1
evaluate_deterministic.py items=1
collect_evidence.py items=1 appeal=0
```

The test asserts:

- `audit_context.source_kind == "structured"`
- `rule_matches.matched_item_count >= 1`
- the matched code includes `011102030020000`
- the bundled rule id is `MI-371500-011102030020000-FREQ-DAILY-1`
- the repeat-frequency rule evaluates to `confirmed`
- evidence candidates contain `EV-RULE-EXPORT-DAILY-FEE`

## Verification Commands

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.skill_templates.yibao_audit.test_rule_export_aligned_fixture -v
```

Result:

```text
Ran 1 test in 0.166s
OK
```

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.skill_templates.yibao_audit.test_match_rules \
  backend.tests.skill_templates.yibao_audit.test_evaluate \
  backend.tests.skill_templates.yibao_audit.test_collect_evidence -v
```

Result:

```text
Ran 11 tests in 0.315s
OK
```

Final focused suite:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.skill_templates.yibao_audit.test_rule_export_aligned_fixture \
  backend.tests.skill_templates.yibao_audit.test_match_rules \
  backend.tests.skill_templates.yibao_audit.test_evaluate \
  backend.tests.skill_templates.yibao_audit.test_collect_evidence \
  backend.tests.unit.test_yibao_appeal_regression -v
```

Result:

```text
Ran 21 tests in 3.367s
OK
```

Business regression receipt:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/run_yibao_appeal_regression.py \
  --fixture-only \
  --output tasks/yibao-appeal-regression-after-rule-alignment-2026-06-21.json
```

Result:

```text
ok=true
deterministic_fixture=pass
secure_live_replay=not_run
external_smoke=not_run
blockers=[]
```

## Decision

Required-check remains deferred.

Current evidence says:

- `chart_qc_0519` can run through the clinical method path.
- Yibao's previous empty deterministic chain was a fixture / rule database alignment problem.
- Yibao did not show that the agent skipped mandatory work.

The next platform decision should be driven by the next real skill target, not by pre-building the deferred packs.
