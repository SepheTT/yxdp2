# PPI Prescription Table Review Skill Closeout

Date: 2026-06-20

## Scope

Built a first real runtime-file skill from the supplied simulated PPI
prescription table:

- Source file used for smoke only: `/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`
- Skill bundle: `storage/skill-templates/ppi-prescription-table-review-v1/`
- Runtime: `deep_agent` + `tool_runtime_v1`
- Data source: uploaded runtime file under `/input`
- Platform KB tools: not used
- Evidence Token: not used; row references use `runtime_file_row`

This is a structural review skill. It parses the prescription table and flags
records needing human review. It does not make final clinical appropriateness
judgments.

## Bundle Files

- `skill.pkg.json`
- `SKILL.md`
- `references/output_contract.md`
- `scripts/parse_ppi_prescriptions.py`

The parser is deterministic and writes `/output/result.json`.

Post-review hardening added:

- top-level `clinical_disclaimer`
- top-level `status_legend`
- strict xlsx header-position validation
- prescription-level forward-fill reset on explicit prescription rows

## Static Validation

Command:

```bash
PYTHONPATH=backend python3 docs/skill-authoring/validator/validate_skill_package.py \
  storage/skill-templates/ppi-prescription-table-review-v1
```

Result:

- `ok=true`
- `errors=0`
- `warnings=0`
- `suggested_runtime_mode=deep_agent`
- `suggested_execution_protocol=tool_runtime_v1`
- `tool_runtime_tools=null`

## Parser Smoke

Input profile:

- Worksheet: `处方点评工作表`
- Medication rows: 122
- Prescriptions: 60
- PPI medication rows: 60
- PPI prescriptions: 60

Parser output:

- `overall_status=needs_review`
- `clinical_disclaimer` present
- `status_legend` defines `passed`, `needs_review`, and `insufficient_info`
- Prescription status counts:
  - `passed=41`
  - `needs_review=19`
- Flag counts:
  - `no_obvious_ppi_indication_hint=19`

The parser rerun output matched the runtime artifact byte-for-byte.

## Runtime Smoke

Local dev run:

- `run_id=d2e11ca7-69f1-41d3-80f8-b5dec1879d23`
- `status=success`
- `runtime_status=ready`
- `execution_protocol=tool_runtime_v1`
- `warnings=null`
- Artifact: `/Users/ryan/.yxdp2/storage/artifacts/d2e11ca7-69f1-41d3-80f8-b5dec1879d23/result.json`
- Artifact size: 45901 bytes

Trace confirms the intended workflow:

1. `list_files /input`
2. `execute_command python3 /skill/scripts/parse_ppi_prescriptions.py ...`
3. `read_file /output/result.json`
4. schema/count confirmation read

The runtime artifact matched a direct parser rerun byte-for-byte.

## Privacy Boundary

The committed skill bundle does not include the uploaded Excel file or runtime
artifact.

The skill output intentionally omits patient IDs and doctor IDs. It keeps
prescription-level traceability through table serial number, prescription date,
department, diagnosis, drug names, and runtime file row references.

The supplied table was described as simulated. If a future run uses real PHI,
the local uploaded file row, copied upload file, run trace, and artifact should
be treated as local PHI residue and cleaned under the applicable runbook.

## Known Product Boundaries

- This skill does not decide final clinical reasonableness.
- This skill does not verify indications against a drug label KB.
- `passed` means only that this structural parser raised no review flag. It
  must not be reported as clinical appropriateness or prescription
  reasonableness.
- Uploaded file row references are not platform Evidence Tokens.
- The local dev DB now contains a smoke skill/version/run/file row unless
  cleaned separately.

## Decision

The supplied 60-prescription simulated table is usable for a real first
business skill. The first version should be treated as a deterministic
structural screening skill, not a clinical adjudication skill.
