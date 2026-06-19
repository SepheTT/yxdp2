# Medication Table File Check Spike Output Contract

The skill writes `/output/result.json`.

## Top Level

```json
{
  "schema_version": "medication_table_file_check_spike_v1",
  "input_file_summary": {},
  "normalized_rows": [],
  "row_issues": [],
  "file_warnings": [],
  "overall_status": "passed"
}
```

## Fields

- `schema_version`: exactly `medication_table_file_check_spike_v1`.
- `input_file_summary`: object with `file_name`, `row_count`,
  `recognized_columns`, and `missing_expected_columns`.
- `normalized_rows`: one object per input row, with `row_number`, `drug_name`,
  `dose_strength`, `frequency`, `route`, and optional `start_or_duration`.
- `row_issues`: list of row-level missing-field issues.
- `file_warnings`: list of file-level warnings.
- `overall_status`: one of `passed`, `needs_review`, or `insufficient_info`.

## Row Issue

```json
{
  "row_number": 2,
  "status": "insufficient_info",
  "missing_fields": ["dose_strength"],
  "message": "Row 2 is missing dose/strength.",
  "row_reference": {
    "source_type": "runtime_file_row",
    "file_name": "synthetic-medication-table.csv",
    "row_number": 2
  }
}
```

## Evidence Boundary

Uploaded file rows are not platform Evidence Tokens. Do not write
`evidence_token_id`, `quote_text`, `doc_title`, or platform KB provenance for
runtime-file rows.
