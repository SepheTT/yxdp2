# P2 Source QA enhanced fix2 — offline verification

## Observed chain and mainline rule

- Q10's generation completed, then semantic review exceeded `max_input_bytes`; the body was withheld. The generation attempt contained no `status` in the patient result projection, so the runner reported an invalid step audit.
- Mainline sets `review_workset_v2` for enhanced contracts (`backend/app/services/agent_controlled_excerpt_contract_service.py:496-504`); newer composable contracts inherit this policy through the v14 policy chain (`backend/app/services/agent_controlled_excerpt_contract_service.py:245-315`). Its caller passes `include_read_workset` to the review builder (`backend/app/services/agent_controlled_excerpt_tool_service.py:4716-4729`). The builder selects every `read_units` ref when that flag is true, then labels cited and uncited units (`backend/app/services/document_source_limited_explanation_service.py:846-873`); the projected model input contains this evidence (`backend/app/services/document_source_limited_explanation_service.py:1178-1185,1206-1225`). Thus uncited complete read units remain review context for conflict and omission checks.
- Mainline measures continuation plus reviewer capacity and, if they cannot fit, closes actions or returns a budget-exhausted terminal rather than clipping source text (`backend/app/services/agent_controlled_excerpt_tool_service.py:2541-2583`). The patient adapter retains its fixed `max_input_bytes` and fails closed when the full review message exceeds it.

## Fix

- Keep the full delivered workset in `Enhanced.assess`; label `candidate_cited` versus `read_context`. No source text is truncated and the input ceiling is unchanged.
- Reserve a review step before checking input capacity. An over-capacity review now records `status=failed`, model, thinking, source and elapsed time, plus a clear capacity reason. `finalize` returns no answer body.
- Record generation attempt status as `failed` until its transport and answer parsing complete, then `completed`; project it into the patient result step. The other enhanced steps already record status and model fields.
- Runner checks the actual thinking source string and required status/model/thinking/elapsed fields, including failed steps; a revised answer requires revision and recheck attempts.

## Checks

- Regression tests were added before implementation and failed because `generation_steps` and `enhanced-audit.mjs` did not exist. See current test files for the cases.
- Fix1's offline command plus `backend.tests.unit.test_patient_record_sourceqa_enhanced_fix2`: **70 tests, 70 passed**. Full output: `offline-tests.txt`.
- `node --test tasks/patient-record-platform/evidence/p2m2/real/enhanced-audit.test.mjs`: **3 tests, 3 passed**. Full output: `runner-tests.txt`.
- `git diff --check` passed. No live replay, model call, database connection, service start/stop or commit was performed.
