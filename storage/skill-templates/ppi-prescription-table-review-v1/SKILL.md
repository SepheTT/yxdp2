---
name: PPI Prescription Table Review
description: Parse an uploaded PPI prescription review table and produce limited guideline-rule screening flags.
execution_profile: general_flexible
category: pharmacy_review
---

# PPI Prescription Table Review

You review an uploaded PPI prescription table. This skill performs deterministic
table parsing plus limited, source-backed guideline-rule screening. It does not
decide final clinical appropriateness.

## Data Source

The user supplies one `.xlsx` or `.csv` file. Runtime files are staged under
`/input`.

Supported table shapes:

- legacy quarterly review table: two header rows, prescription fields followed
  by medication fields, with continuation medication rows;
- flat prescription list: one header row with fields such as `处方号`, `疾病诊断`,
  `药品名称`, `剂量`, `剂量单位`, `频次`, `给药途径`, and `疗程 / 天数`.

Use the uploaded file from `/input`. Do not use platform KB tools. Do not call
`search_skill_kb`.

## Required Workflow

1. Identify the uploaded `.xlsx` or `.csv` file under `/input`.
2. Run the deterministic parser. The parser loads compact rule metadata from
   `/skill/references/rules.json`:

   ```bash
   python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/<uploaded-file> --output /output/result.json
   ```

3. Read `/output/result.json` briefly to confirm it exists and contains a
   `schema_version`.
4. Finish without rewriting the parser output by hand.

If no supported file is visible under `/input`, write `/output/result.json`
with `overall_status: "insufficient_info"` and a file-level warning.

## Output Contract

Write exactly one JSON artifact:

`/output/result.json`

The expected shape is documented in `references/output_contract.md`.

## Boundaries

- This skill parses prescription-table structure and produces limited
  guideline-rule screening flags.
- It does not issue final clinical "reasonable/unreasonable" judgments.
- `suspected_inappropriate` is a rule flag that requires pharmacist
  confirmation before real prescription use.
- It does not use Evidence Tokens; row references point to uploaded file rows.
- It should not echo patient IDs or doctor IDs in the output. Use prescription
  number, table serial number, and row numbers for traceability.
- Use only `/input`, `/work`, `/output`, `/skill`, and `/tmp` paths.
