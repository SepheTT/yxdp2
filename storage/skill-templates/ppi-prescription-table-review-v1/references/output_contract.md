# PPI Prescription Table Review Output Contract

The skill writes `/output/result.json`.

## Top Level

```json
{
  "schema_version": "ppi_prescription_table_review_v3",
  "clinical_disclaimer": "This output is a deterministic table-and-rule screening result only...",
  "status_legend": {},
  "dimension_assessability_legend": {},
  "rule_metadata": {},
  "input_file_summary": {},
  "aggregate_counts": {},
  "prescriptions": [],
  "file_warnings": [],
  "overall_status": "needs_review"
}
```

## Fields

- `schema_version`: exactly `ppi_prescription_table_review_v3`.
- `clinical_disclaimer`: required statement that this output is deterministic
  screening only and is not a clinical appropriateness judgment.
- `status_legend`: required definitions of each status value.
- `dimension_assessability_legend`: required definitions of assessability
  labels.
- `rule_metadata`: rules schema/version/counts and real-use guardrails.
- `input_file_summary`: source file name, sheet name when applicable, row
  counts, prescription count, medication-row count, and PPI-row count.
- `aggregate_counts`: counts by prescription status, flag code, dimension, and
  rule status.
- `prescriptions`: one object per prescription.
- `file_warnings`: file-level parse or shape warnings.
- `overall_status`: one of `screen_clear`, `needs_review`,
  `suspected_inappropriate`, or `insufficient_info`.

## Status Semantics

`status` and `overall_status` are parser screening states, not clinical
conclusions.

- `screen_clear`: no configured rule raised a concern. It does not mean the
  prescription is clinically reasonable.
- `needs_review`: the parser found a heuristic, contextual guideline trigger,
  or field issue requiring human review.
- `suspected_inappropriate`: a source-backed rule appears to be violated, but
  pharmacist confirmation is required.
- `insufficient_info`: the uploaded table lacks enough structure or required
  fields for this parser.

Do not use these statuses as final prescription-reasonableness statistics.
`suspected_inappropriate` must not be reported as a final inappropriate
prescription count.

## Dimension Assessability

Each prescription includes `dimension_assessability` for the five pharmacist
review dimensions. A dimension can be:

- `assessable`: the uploaded table contains the data needed for configured
  rules in this dimension.
- `partial`: the uploaded table supports limited screening only.
- `not_assessable_from_table`: required clinical data is absent.

This skill must not claim that it completed a full five-dimension clinical
review.

## Prescription Object

```json
{
  "serial_no": "1",
  "prescription_no": "53416",
  "prescription_date": "2026-01-02",
  "gender": "女",
  "age_text": "27岁",
  "department": "消化内科门诊",
  "diagnosis": "食管炎",
  "medication_count": 2,
  "ppi_drugs": ["雷贝拉唑钠肠溶片"],
  "dimension_assessability": {},
  "flags": [],
  "status": "screen_clear",
  "row_reference": {
    "source_type": "runtime_file_row",
    "first_row": 4,
    "last_row": 5
  }
}
```

The output should not include patient IDs or doctor IDs.

`prescription_date` is optional because supported flat prescription-list
exports may not include a separate date column. Missing date alone must not be
treated as a clinical rule failure.

## Flag Object

```json
{
  "code": "omeprazole_or_esomeprazole_with_clopidogrel",
  "rule_id": "omeprazole_or_esomeprazole_with_clopidogrel",
  "dimension": "drug_interaction",
  "status": "suspected_inappropriate",
  "severity": "suspected_inappropriate",
  "reason": "Prescription contains omeprazole with clopidogrel...",
  "evidence_refs": [
    {"source_id": "ppi_prescription_review_rules", "pages": [3]}
  ],
  "pharmacist_confirmation_required": true,
  "row_reference": {
    "source_type": "runtime_file_row",
    "row_number": 8
  }
}
```

## Evidence Boundary

Uploaded file rows are not platform Evidence Tokens. Do not write
`evidence_token_id`, `quote_text`, `doc_title`, or platform KB provenance for
runtime-file rows.
