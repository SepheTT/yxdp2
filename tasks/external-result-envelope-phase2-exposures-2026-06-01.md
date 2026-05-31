# External Result Envelope Phase 2 Exposure Record

Date: 2026-06-01
Branch: `codex/external-result-envelope`
Phase 1 code commit: `b40849ce feat: add opt-in external result envelope`

## Created exposures

| Display name | Tenant | external_skill_id | exposure_id | skill | skill_version_id | version_label | adapter | output_schema_version |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 病历质控0601 | `hospital-a` | `chart_qc_0601.v1` | `b911d33b-b32e-40a6-99d1-65f3b640f525` | `病历质控0519` / `chart_qc_0519` | `351d9b69-9e3e-47c5-afd4-27dbaedfc16e` | `0519-package-rules-20260529073122` | `case_review_pdf` | `case_review_report/v1` |
| 医保审核0601 | `hospital-a` | `insurance_appeal_0601.v1` | `471ba22a-ff84-45a6-87ba-5ef33bfc08d0` | `医保申诉` / `yibao_appeal` | `edca110b-bb2d-4c4a-aae4-ea31f8d8b9b2` | `yibao-appeal-deep-agent-20260528160455` | `general_file_skill` | `yibao_appeal_result/v1` |
| PPI-Single点评0601 | `hospital-b` | `medication_analysis_0601.v1` | `3d2709d2-e7ff-445a-afd1-6e234b59d04b` | `PPI-Single点评` / `platform-ppi-single-json-v1` | `c78edaca-1bd3-44bc-9d6d-930f56fd2b2e` | `v1.0.0` | `clinical_prescription_review` | `record_findings_v1` |

All three new exposures are `active` and have:

```json
{
  "result_envelope_version": "external_result_envelope/v1"
}
```

The existing tenant API keys were reused. No new plaintext API key was generated or recorded.

## Version choice note

`病历质控0601` intentionally uses the current published `病历质控0519` version `351d9b69-9e3e-47c5-afd4-27dbaedfc16e`, per user decision.

The old `chart_qc_0519.v1` exposure remains pinned to `48245d82-bea1-42a4-abb7-509f98f893a4`, which is currently `is_published = 0`. Creating a sibling exposure against that exact old version was blocked by readiness with `SKILL_VERSION_NOT_PUBLISHED`.

## Verification

DB readback confirmed:

- Old exposures do not have `result_envelope_version`.
- New `0601` exposures have `result_envelope_version = "external_result_envelope/v1"`.
- New wrappers project to:
  - `chart_qc_0601.v1` -> `output_schema_version = "case_review_report/v1"`
  - `insurance_appeal_0601.v1` -> `output_schema_version = "yibao_appeal_result/v1"`
  - `medication_analysis_0601.v1` -> `output_schema_version = "record_findings_v1"`

Public result contract for the new exposures:

```json
{
  "result": {
    "schema_version": "external_result_envelope/v1",
    "output_schema_version": "...",
    "output_json": {}
  }
}
```

