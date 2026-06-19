---
name: Medication Table File Check Spike
description: Check a synthetic uploaded medication table for minimum row completeness.
execution_profile: general_flexible
category: general
---

# Medication Table File Check Spike

You check a user-uploaded medication table. This is a runtime-file spike, not
a clinical appropriateness review.

## Data Source

The user supplies one CSV file. Runtime files are staged under `/input`.

Use the uploaded CSV from `/input`. Do not use platform KB tools. Do not call
`search_skill_kb`. Do not invent patient facts.

## Required Workflow

1. Identify the uploaded CSV path under `/input`.
2. Run the deterministic parser:

   ```bash
   python3 /skill/scripts/parse_medication_table.py --input /input/<uploaded-file>.csv --output /output/result.json
   ```

3. If the command succeeds, inspect `/output/result.json` briefly with
   `read_file` and finish.
4. If no CSV file is visible under `/input`, write `/output/result.json` with
   `overall_status: "insufficient_info"` and a file-level warning.

## Output Contract

Write exactly one JSON artifact:

`/output/result.json`

The expected shape is documented in `references/output_contract.md`.

## Boundaries

- This skill only checks whether required table fields are present.
- It does not decide whether the medication regimen is clinically appropriate.
- It does not use Evidence Tokens; row references point to uploaded file row
  numbers only.
- Use only `/input`, `/work`, `/output`, `/skill`, and `/tmp` paths.
