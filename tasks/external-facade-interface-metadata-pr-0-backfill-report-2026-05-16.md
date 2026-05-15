# External Facade Interface Metadata Backfill Report - PR 0

Date: 2026-05-16
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-skill-external-api`
Schema version: `external-interface/v1`

## Scope

PR 0 adds version-level external interface metadata without changing runtime skill logic:

- defines the `external-interface/v1` contract parser/validator;
- audits the Batch 1 candidate capabilities;
- backfills only the current exact published `insurance_appeal` version;
- leaves `skill_versions.launch_contract_json` untouched;
- creates no metadata-only skill version.

## Candidate Audit

### `insurance_appeal`

- candidate_count: `3`
- selected skill: `医保申诉`
- skill_code: `yibao-appeal`
- skill_id: `a7f7744b-5129-43ff-9d76-d363a891b529`
- skill_version_id: `6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20`
- version_label: `v0.1.2-restored-bundle-20260513150849`
- execution_profile: `general_flexible`
- runtime_mode: `deep_agent`
- runtime_adapter: `deep_agent`
- runtime_status: `ready`
- bundle_status: `ready`
- local backfill result: inserted once, second run reported existing

Backfilled interface:

```json
{
  "schema_version": "external-interface/v1",
  "accepts_text": true,
  "accepts_files": true,
  "files_required": true,
  "file_count": {
    "min": 1,
    "max": 5
  },
  "file_policy": {
    "allowed_content_types": [
      "application/pdf"
    ],
    "max_file_size_bytes": 52428800
  },
  "domain_shape": "general_task",
  "runtime_file_purpose": "appeal_materials",
  "result_shape": "general_result",
  "caller_supplied_fields": [
    "input.input_text",
    "files"
  ],
  "admin_fixed_fields": [
    "skill_id",
    "skill_version_id"
  ]
}
```

### `follow_up`

- candidate_count: `0`
- skip_reason: `no_current_db_evidence`
- Batch 1 action: skipped

### `medication_analysis_general`

- candidate_count: `0`
- skip_reason: `no_current_db_evidence`
- Batch 1 action: skipped

## Commands Run

```bash
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_metadata.py --dry-run --format markdown
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_metadata.py --format markdown
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_metadata.py --format markdown
```

The first real run inserted the `医保申诉` row. The second real run inserted no row and reported the existing row, confirming `ON CONFLICT (skill_version_id) DO NOTHING` behavior.

## Boundary Checks

- No `skill_versions` row was inserted or updated.
- No `launch_contract_json` field was changed.
- No runtime adapter reads this metadata in PR 0.
- `follow_up` and `medication_analysis_general` are not backfilled without current DB evidence.

## Readiness Resolver Sample

After the metadata row exists, the PR A readiness resolver classifies the same exact `医保申诉` version as a file-driven general task, but keeps it blocked until PR B implements `general_file_skill`:

```json
{
  "status": "blocked",
  "interface": {
    "label": "File Task API",
    "adapter_kind": "general_file_skill",
    "implemented": false
  },
  "blockers": [
    {
      "code": "ADAPTER_NOT_IMPLEMENTED",
      "message": "File Task API is not available in this deployment."
    }
  ],
  "suggested_file_policy": {
    "max_files": 5,
    "allowed_content_types": [
      "application/pdf"
    ],
    "max_file_size_bytes": 52428800
  }
}
```
