# P2 Source QA enhanced fix1 — offline verification

## Goal and observed cause

Q10's answerability model returned a completed response, but the patient enhanced adapter decoded streamed text with `json.loads(raw)` and raised `JSONDecodeError` before the legacy answerability host validation. The adapter also hand-built the prompt without mainline `call_structured` and its first-attempt schema. This was reproduced by the new regression suite before implementation: fenced JSON, `<think>` prefix and explanatory text all failed in the old adapter.

## Resolution

- Answerability now calls the same `document_rag_answerability` task prompt, `DocumentRagAnswerabilityResult`, deterministic controls and initial schema as mainline. Retry passes `response_json_schema=None`.
- The patient-only exact resolved provider is passed into `call_structured`; it bypasses task-route resolution and mock/remote fallback. Both the model name and task must match. A per-call thinking override sets qwen3.8-27b's top-level `enable_thinking=false`. No global setting or KB route changes.
- Review, recheck and revision stream with an output-schema function tool and use the shared `_loads_jsonish_object` parser for text fallback. Existing host review and Source QA answer validation remain authoritative.
- JSON/shape failure keeps at most 2000 characters under the failed patient's enhanced step `raw_excerpt`, persisted through its existing `state_json` checkpoint. The excerpt is not logged.

## Verification

Command, with `PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python` and `PYTHONPATH=backend`:

```sh
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py \
  backend.tests.unit.test_patient_record_sourceqa_isolation \
  backend.tests.unit.test_patient_record_sourceqa_trial \
  backend.tests.unit.test_patient_record_sourceqa_enhanced_fix1 \
  backend.tests.unit.test_patient_record_sourceqa_enhanced_runtime \
  backend.tests.unit.test_patient_record_sourceqa_answerability_policy \
  backend.tests.unit.test_patient_record_sourceqa_enhanced \
  backend.tests.unit.test_patient_record_sourceqa_fix2
```

Result: 67 tests, 67 passed. Full offline output: `offline-tests.txt`. `git diff --check` passed. Tests guard against model calls, database connections, service starts, and private input reads. No real-model replay was run.

## Scope

Now: close the verified JSON parsing and thinking/route mismatch. Later: a separately authorized Q10 real replay. Not needed: global `system_settings`, KB routing, or deployment changes.
