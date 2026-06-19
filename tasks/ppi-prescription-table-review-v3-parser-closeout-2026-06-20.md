# PPI Prescription Table Review v3 Parser Closeout

Date: 2026-06-20

## Scope

Implemented Step 4 and Step 5 for `ppi-prescription-table-review-v1`:

- parser now loads `references/rules.json`;
- v3 output includes guideline-rule findings;
- v3 output includes `dimension_assessability`;
- v3 output keeps runtime-file row references;
- no LLM, platform KB, Evidence Tokens, ECL, UI, or PHI workflow was added.

## Files Changed

- `storage/skill-templates/ppi-prescription-table-review-v1/SKILL.md`
- `storage/skill-templates/ppi-prescription-table-review-v1/references/output_contract.md`
- `storage/skill-templates/ppi-prescription-table-review-v1/references/rules.json`
- `storage/skill-templates/ppi-prescription-table-review-v1/scripts/parse_ppi_prescriptions.py`
- `backend/tests/unit/test_ppi_prescription_table_review_v3_parser.py`

Related Step 1-2 files:

- `storage/skill-templates/ppi-prescription-table-review-v1/references/evidence_sources.json`
- `tasks/ppi-prescription-table-review-v3-rule-draft-closeout-2026-06-20.md`

## Static Checks

- `python3 -m py_compile .../parse_ppi_prescriptions.py`: pass
- `python3 -m json.tool references/rules.json`: pass
- `python3 -m json.tool references/evidence_sources.json`: pass
- `docs/skill-authoring/validator/validate_skill_package.py`: `ok=true`,
  `errors=[]`, `warnings=[]`
- `python3 -m unittest backend.tests.unit.test_ppi_prescription_table_review_v3_parser -v`: 2 tests pass
- `git diff --check`: pass

## Implementation Review Fixes

Two implementation issues found during adversarial review were fixed before
submission:

1. Specific PPI alias matching now removes shorter aliases contained within a
   longer same-drug alias. For example, `艾司奥美拉唑` no longer generates a
   finding reason that also names standalone `奥美拉唑`.
2. Prescription-level status ranking now surfaces `suspected_inappropriate`
   above `insufficient_info`, so a suspected DDI is not hidden by a missing
   prescription field.

Regression coverage:

- `test_esomeprazole_clopidogrel_reason_uses_specific_alias`
- `test_suspected_status_is_not_hidden_by_insufficient_info`

## Runtime Smoke

Input file:

- `/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`
- user-confirmed simulated/de-identified data

Local dev run:

- `run_id`: `29deda1b-11f1-4ed1-b5f9-4486f9919228`
- `skill_id`: `5e92b546-3146-457f-a871-4483fb0d4039`
- `version_id`: `07755e8d-8646-4aea-ae7c-acd12c587829`
- `file_id`: `c36fd083-4aae-46c6-8f35-55a7f5376f83`
- `runtime_status`: `ready`
- `general_runs.status`: `success`
- `duration_ms`: `25524`
- `publish_warnings`: none
- `runtime_warnings`: none

Artifact:

- `/Users/ryan/.yxdp2/storage/artifacts/29deda1b-11f1-4ed1-b5f9-4486f9919228/result.json`
- size: `198138` bytes
- SHA256: `b44d51c165c575f7b2c7c0eac797caf0e38a0003ae795e9368a388bfa7625589`

Trace evidence:

- `list_files(path="/input")` saw `ppi-v3-simulated-prescriptions.xlsx`
- `execute_command` ran
  `python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/ppi-v3-simulated-prescriptions.xlsx --output /output/result.json`

Byte comparison:

- parser rerun with the same uploaded filename produced the same SHA256:
  `b44d51c165c575f7b2c7c0eac797caf0e38a0003ae795e9368a388bfa7625589`
- byte equality: true

## Output Counts

Input summary:

- medication rows: 122
- prescriptions: 60
- PPI medication rows: 60
- PPI prescriptions: 60

Status counts:

- `screen_clear`: 18
- `needs_review`: 42
- `suspected_inappropriate`: 0
- `insufficient_info`: 0

Rule status counts:

- `needs_review`: 43

Dimension counts:

- `indication_assessment`: 41
- `duplicate_therapy`: 1
- `dosage_administration`: 1
- `drug_interaction`: 0

Flag counts:

- `ppi_no_obvious_indication_context`: 21
- `lprd_or_gerd_context_requires_duration_review`: 13
- `antithrombotic_or_nsaid_context_requires_indication_review`: 7
- `pediatric_ppi_requires_weight_based_review`: 1
- `ppi_h2ra_or_antacid_combination_review`: 1

Rule metadata:

- rules loaded: 12
- `suspected_inappropriate` configured rules: 2
- `suspected_inappropriate` hits in this simulated table: 0

## Synthetic Suspected-Rule Check

A temporary local CSV under `/tmp/ppi_v3/` was used to confirm that the two
remaining hard rules can fire:

- `omeprazole_or_esomeprazole_with_clopidogrel`: produced
  `suspected_inappropriate`
- `ppi_with_selected_antiviral_interaction`: produced
  `suspected_inappropriate`

The temporary CSV/result files are not committed.

## PHI / Identifier Scan

The runtime artifact was scanned for:

- `患者ID`
- `医生工号`
- `c[0-9]{7}`
- `001409`

All checks returned false. The output keeps prescription/table traceability but
does not echo patient ID or doctor ID fields.

## Known Limits

- This is still a screening tool, not final clinical adjudication.
- The table does not support full assessment of renal/liver function, weight,
  pregnancy/lactation status, treatment duration, lab monitoring, symptoms,
  procedure context, or oral tolerance.
- `suspected_inappropriate` remains a rule flag requiring pharmacist
  confirmation before real prescription use.
- No configured `suspected_inappropriate` rule fired on the current simulated
  60-prescription table.

## Decision

Step 4 and Step 5 are complete for simulated/local review. Next gate should be
adversarial implementation review focused on:

- faithful execution of `status_on_match`;
- no mixing of `needs_review` and `suspected_inappropriate`;
- `dimension_assessability` presence and honesty;
- no PHI leakage;
- row-reference preservation;
- whether any rule should remain disabled until pharmacist sign-off.
