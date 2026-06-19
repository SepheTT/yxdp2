# Skill Rule Regression Minimal Plan

Date: 2026-06-20

## Purpose

Build a minimal rule-regression harness for professional skills, starting with
`ppi-prescription-table-review-v1`.

This is not a medical-quality evaluator. It does not decide whether a rule is
clinically correct. It only checks that the skill's deterministic rule behavior
stays stable, explainable, and bounded after parser or `rules.json` changes.

## Problem

The PPI skill now has source-backed rules and a parser that executes them. The
next risk is regression drift:

- a `needs_review` rule accidentally becomes `suspected_inappropriate`;
- a hard DDI rule stops firing;
- a false positive reappears because of alias substring matching;
- a missing-field case hides a safety signal;
- output loses required disclaimers or row references;
- patient/doctor identifiers leak back into output.

These are harness/runtime quality problems. They are separate from pharmacist
validation of whether the clinical rules themselves are correct.

## Non-Goals

- Do not build a general eval platform.
- Do not run LLMs.
- Do not run DB/runtime smoke in this first pass.
- Do not judge clinical correctness.
- Do not add UI.
- Do not add Evidence Tokens or ECL.
- Do not commit the original 60-row Excel file.
- Do not create PHI fixtures.

## Design

Add skill-local regression fixtures:

```text
storage/skill-templates/ppi-prescription-table-review-v1/eval/
  cases/
    esomeprazole_clopidogrel.csv
    missing_diagnosis_with_clopidogrel.csv
    warfarin_monitoring.csv
    tki_absorption_review.csv
    single_esomeprazole_no_duplicate.csv
    pcab_combination_review.csv
    xlsx_merged_rows_structure.xlsx
    header_mismatch_fail_safe.csv
  expected.json
```

Add one focused unit test:

```text
backend/tests/unit/test_ppi_prescription_table_review_regression.py
```

The unit test runs the committed deterministic parser with each fixture and
checks `expected.json`.

## Fixture Rules

Fixtures must be synthetic and minimal:

- no patient IDs;
- no doctor IDs;
- use stable fake prescription numbers such as `CASE-001`;
- include only fields required by the table parser;
- keep each case small enough to inspect by eye.

Do not copy rows from the user's 60-row Excel into repo fixtures.

## Expected Schema

`expected.json` should be simple and repo-readable:

```json
{
  "schema_version": "skill_rule_regression_expected_v1",
  "cases": [
    {
      "case_id": "esomeprazole_clopidogrel",
      "input": "cases/esomeprazole_clopidogrel.csv",
      "expected": {
        "overall_status": "suspected_inappropriate",
        "required_flags": [
          "omeprazole_or_esomeprazole_with_clopidogrel"
        ],
        "forbidden_flags": [
          "ppi_duplicate_or_pcab_combination"
        ],
        "required_fields": [
          "clinical_disclaimer",
          "status_legend",
          "dimension_assessability_legend",
          "rule_metadata"
        ],
        "forbidden_text_patterns": [
          "患者ID",
          "医生工号",
          "c[0-9]{7}"
        ]
      }
    }
  ]
}
```

Keep the schema intentionally small. Add fields only when a real fixture needs
them.

## Initial PPI Cases

### Case 1: Esomeprazole + clopidogrel

Goal:

- required flag: `omeprazole_or_esomeprazole_with_clopidogrel`
- overall status: `suspected_inappropriate`
- reason must name `艾司奥美拉唑`
- reason must not name `奥美拉唑、艾司奥美拉唑`

This locks the alias substring bug fixed in v3.

### Case 2: Missing diagnosis + esomeprazole + clopidogrel

Goal:

- required flag: `omeprazole_or_esomeprazole_with_clopidogrel`
- required flag: `missing_required_prescription_field`
- prescription/overall status: `suspected_inappropriate`

This locks the rule that safety signals should not be hidden by
`insufficient_info`.

### Case 3: PPI + warfarin

Goal:

- required flag: `ppi_with_warfarin_monitoring_needed`
- forbidden status: `suspected_inappropriate`
- expected status: `needs_review`

This confirms monitoring-context rules do not become hard inappropriate flags.

### Case 4: PPI + TKI absorption-risk example

Goal:

- required flag: `ppi_with_tki_absorption_risk`
- expected status: `needs_review`
- forbidden status: `suspected_inappropriate`

### Case 5: Single esomeprazole only

Goal:

- forbidden flag: `ppi_duplicate_or_pcab_combination`
- status should not be `suspected_inappropriate`

This locks the duplicate/PPI alias behavior.

### Case 6: PPI + P-CAB

Goal:

- required flag: `ppi_duplicate_or_pcab_combination`
- expected status: `needs_review`
- forbidden status: `suspected_inappropriate`

This locks the earlier source-review decision that PPI/P-CAB is a review
trigger, not a hard rule.

### Case 7: XLSX merged-row structure

Goal:

- use a small synthetic XLSX with the same two-header-row shape as the uploaded
  quarterly table;
- include merged prescription header cells and blank continuation rows;
- verify forward-fill groups continuation drug rows under the correct
  prescription;
- required flag: `omeprazole_or_esomeprazole_with_clopidogrel`;
- expected prescription count and medication-row count are stable.

This covers the real XLSX parser path, not only the CSV rule engine path.

### Case 8: Header mismatch fail-safe

Goal:

- use a malformed synthetic CSV with a wrong drug-name header;
- expected status: `insufficient_info`;
- no clinical rule flags should fire.

This locks the parser's fail-safe behavior for table-shape drift.

## Test Behavior

The unit test should:

1. iterate `expected.json`;
2. run `parse_ppi_prescriptions.py --input <case> --output <tmp/result.json>`;
3. collect all output flag codes and statuses;
4. assert required flags are present;
5. assert forbidden flags are absent;
6. assert forbidden statuses are absent when declared;
7. assert required top-level fields are present;
8. assert forbidden text patterns do not appear in the output JSON;
9. for case-specific reason checks, assert the required or forbidden snippets.

Use subprocess execution rather than importing the parser as a backend module.
That mirrors how the skill actually runs in `tool_runtime_v1`.

## Acceptance Criteria

- All fixtures are committed under the skill bundle.
- No fixture contains patient/doctor identifiers.
- The new unit test passes.
- The focused v3 parser bug tests still pass.
- The XLSX fixture covers the table-shape path: header validation,
  continuation-row forward-fill, and prescription grouping.
- `validate_skill_package.py` still returns `ok=true`.
- `git diff --check` is clean.

## Future Extension Boundary

If this pattern proves useful, later skills can adopt the same convention:

```text
<skill>/eval/cases/
<skill>/eval/expected.json
backend/tests/unit/test_<skill>_rule_regression.py
```

Do not generalize into a shared runner until at least two real skills need it.

## Decision

Implement the PPI-only minimal regression harness first. Revisit shared tooling
only after another professional skill needs the same fixture format.
