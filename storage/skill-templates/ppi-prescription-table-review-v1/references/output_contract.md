# PPI Prescription Table Review Output Contract

The skill writes `/output/result.json`.

## Top Level

```json
{
  "schema_version": "ppi_prescription_table_review_v1",
  "clinical_disclaimer": "This output is a structural screening result only...",
  "status_legend": {},
  "input_file_summary": {},
  "aggregate_counts": {},
  "prescriptions": [],
  "file_warnings": [],
  "overall_status": "passed"
}
```

## Fields

- `schema_version`: exactly `ppi_prescription_table_review_v1`.
- `clinical_disclaimer`: required statement that this output is structural
  screening only and is not a clinical appropriateness judgment.
- `status_legend`: required definitions of each status value.
- `input_file_summary`: source file name, sheet name when applicable, row
  counts, prescription count, medication-row count, and PPI-row count.
- `aggregate_counts`: counts by prescription status and flag code.
- `prescriptions`: one object per prescription.
- `file_warnings`: file-level parse or shape warnings.
- `overall_status`: one of `passed`, `needs_review`, or `insufficient_info`.

## Status Semantics

`status` and `overall_status` are parser screening states, not clinical
conclusions.

- `passed`: no structural review flag was raised by this parser. It does not
  mean the prescription is clinically reasonable.
- `needs_review`: the parser found a heuristic or field issue requiring human
  review.
- `insufficient_info`: the uploaded table lacks enough structure or required
  fields for this parser.

The `indication_hint` field is based on simple keyword matching. It can miss
valid indications and can match text that still requires clinical review. Do
not use these statuses as final prescription-reasonableness statistics.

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
  "indication_hint": "gi_diagnosis",
  "flags": [],
  "status": "passed",
  "row_reference": {
    "source_type": "runtime_file_row",
    "first_row": 4,
    "last_row": 5
  }
}
```

The output should not include patient IDs or doctor IDs.

## Flag Object

```json
{
  "code": "missing_required_drug_field",
  "severity": "needs_review",
  "message": "Medication row 8 is missing dose.",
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
