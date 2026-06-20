# Weak Model Execution Smoke v0 — 2026-06-20T15:07:35.719480+00:00

Scope: structural execution only. This does not judge clinical correctness or model quality.

- model: `qwen3.6-27b`
- llm_mock_mode: `False`
- llm_enabled: `True`
- llm_api_key_present: `True`
- model_registry_enabled: `true`
- real_llm_configured: `True`
- overall_passed: `True`

## Target Results

### ppi

- skill_name: `PPI Prescription Table Review`
- skill_version_id: `99d5f1c0-e1c1-4b5f-98ec-d93f961a282b`
- run_id: `weak-smoke-v0-ppi-150735`
- status: `success`
- duration_ms: `35834`
- run_exception: `None`
- error_text: `None`
- passed: `True`
- artifacts: `result.json`
- checks:
  - `expected_artifacts_present`: `True`
  - `expected_trace_terms_present`: `True`
  - `no_phi_pattern_hits`: `True`
  - `ppi_disclaimer_present`: `True`
  - `ppi_prescriptions_present`: `True`
  - `status_success`: `True`

### yibao

- skill_name: `医保申诉`
- skill_version_id: `562c24bf-e777-46ae-b0f2-acbf749e7e9e`
- run_id: `weak-smoke-v0-yibao-150811`
- status: `success`
- duration_ms: `165026`
- run_exception: `None`
- error_text: `None`
- passed: `True`
- artifacts: `audit_result.json, yibao_appeal_result.json, 医保自查报告.md`
- checks:
  - `expected_artifacts_present`: `True`
  - `expected_trace_terms_present`: `True`
  - `no_phi_pattern_hits`: `True`
  - `status_success`: `True`
  - `yibao_result_artifact_present`: `True`
  - `yibao_validation_trace_present`: `True`

## Boundaries

- Does not evaluate medical correctness.
- Does not compare multiple weak models.
- Does not add a reusable eval platform.
- A failure should be classified as authoring/prompt/runtime before adding new platform features.
- If `real_llm_configured` is false, the smoke is blocked rather than failed by the weak model.
