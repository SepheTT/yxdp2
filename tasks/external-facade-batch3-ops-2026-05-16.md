# External Facade Batch 3 Ops Runbook

Date: 2026-05-16
Scope: PR C/D/E admin exposure API, minimal Skill Detail External API tab, and `insurance_appeal.v1` smoke.

## Safety Defaults

- Do not expose a skill unless the readiness resolver returns `status=ready`.
- Do not let admins choose `adapter_kind`; it is derived from the version-level external interface metadata.
- `validate-request` is the default test action. It validates request shape, idempotency key presence, file count, content type, file size, and readiness. It must not create runs, import files, call workers, or call LLMs.
- Real test runs require explicit confirmation: "This will run the model and may consume LLM credits."
- Idempotency remains key-only. Reusing the same key with a different body returns the first response and adds `X-Idempotency-Mismatch: true`.

## Schema Preflight

Run on every target before enabling the UI:

```bash
PYTHONPATH=backend python3 backend/scripts/external_facade_schema_preflight.py --format markdown
```

Expected:

- `root_cause.classification=schema_ok`
- `skill_version_external_interfaces` exists
- `general_runs.runtime_origin` and `review_runs.runtime_origin` exist
- `external_idempotency_keys.first_request_fingerprint_json` exists
- `external_idempotency_keys.replay_warning_json` exists
- partial unique indexes on `general_runs.external_run_id` and `review_runs.external_run_id` are unique and partial on non-null values

If the target uses Alembic, apply:

```bash
cd backend
PYTHONPATH=. alembic upgrade head
```

If the target uses `init_db()`, deploy the image and rerun preflight. Do not drop live facade tables as a rollback strategy.

## Metadata Row

Verify the exact published `医保申诉` version has external metadata:

```bash
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_metadata.py --dry-run --format markdown
```

The expected interface is:

- `schema_version=external-interface/v1`
- `domain_shape=general_task`
- `accepts_text=true`
- `accepts_files=true`
- `files_required=true`
- `file_count.min=1`
- `file_count.max=5`
- `file_policy.allowed_content_types=["application/pdf"]`
- `file_policy.max_file_size_bytes=52428800`
- `result_shape=general_result`

Do not update `skill_versions.launch_contract_json` and do not create metadata-only skill versions.

## Create Exposure

Use the Skill Detail `External API` tab:

1. Select the published `医保申诉` version.
2. Enter the tenant id, for example `hospital-a`.
3. Confirm `status=Ready`, recommended interface `File Task API`, and pinned version label/id.
4. Create exposure.
5. Record the API key immediately. It is displayed once.

Backend endpoint:

```http
POST /api/v1/admin/external/exposures
```

The request must include `tenant_id`, `skill_id`, `skill_version_id`, `external_skill_id`, `display_name`, and optional tightening `file_policy`. It must not include `adapter_kind`.

Exposure file policy may only tighten the version contract:

- max files `<= 5`
- content types subset of `application/pdf`
- max file size `<= 52428800`

## Validate Request

Use the UI default action or call:

```http
POST /api/v1/admin/external/exposures/{exposure_id}/validate-request
```

Example body:

```json
{
  "idempotency_key": "case-001",
  "request": {
    "external_skill_id": "insurance_appeal.v1",
    "input": {
      "input_text": "请基于上传材料生成医保申诉要点。"
    },
    "options": {
      "mode": "production",
      "client_reference_id": "case-001"
    }
  },
  "files": [
    {
      "client_file_id": "case_1",
      "original_name": "case.pdf",
      "content_type": "application/pdf",
      "size_bytes": 1024
    }
  ]
}
```

Validation success does not prove the runtime works; it proves the request is shaped correctly and the exposure is ready.

## Generated Curl

File Task API examples must include timeout guidance:

```bash
curl --max-time 300 -X POST "$API_BASE/external/skill-runs" \
  -H "Authorization: Bearer <external-api-key>" \
  -H "Idempotency-Key: case-001" \
  -F 'request={"external_skill_id":"insurance_appeal.v1","input":{"input_text":"请基于上传材料生成医保申诉要点。"},"options":{"mode":"production","client_reference_id":"case-001"}}' \
  -F 'case_1=@/path/to/case.pdf;type=application/pdf'
```

Because `cancel_guarantee.running_compute=none`, clients should use their own request timeout and poll `GET /external/skill-runs/{external_run_id}`.

## Smoke Script

The smoke script is intentionally gated. Without `--confirm-real-run`, it prepares/verifies setup and exits before creating a model-consuming run or rotating an existing tenant API key.

Dry setup:

```bash
PYTHONPATH=backend python3 backend/scripts/external_insurance_appeal_smoke.py --setup
```

Real smoke with a de-identified PDF:

```bash
PYTHONPATH=backend python3 backend/scripts/external_insurance_appeal_smoke.py \
  --setup \
  --pdf /path/to/deidentified-insurance-appeal.pdf \
  --confirm-real-run
```

When an exposure already exists, `--confirm-real-run` may rotate the tenant's shared external API key so the script can receive a plain key for the public multipart request. Any concurrent client using the old key will receive `401` after that rotation.

The script checks:

1. schema and metadata are present;
2. tenant, facade user, system install, key, and exposure exist;
3. public multipart create succeeds;
4. facade worker reaches a terminal state;
5. external result does not contain keys from the shared internal projection denylist (`general_run_id`, `review_run_id`, `file_id`, `storage_key`, `stored_path`, `internal_error`, `case_id`, `run_id`) or underscore-prefixed keys;
6. `general_runs.external_run_id`, `runtime_origin='external_facade'`, and `input_files_json` are populated;
7. ordinary library listing does not expose imported `external_facade` files;
8. admin inspect returns artifact diagnostics.

## Troubleshooting

- `EXTERNAL_INPUT_CONTRACT_MISSING`: run the metadata backfill check; do not infer from `capability_type`.
- `EXPOSURE_NOT_READY`: inspect resolver blockers first. Common blockers are inactive facade user or missing install gate.
- `FILE_POLICY_WIDENS_VERSION_CONTRACT`: reduce file count, content types, or max size.
- `REQUEST_VALIDATION_FAILED`: use `validate-request` before real run.
- `EXTERNAL_CAPACITY_EXCEEDED`: global active external run cap is full; wait for terminal runs or inspect stale workers.
- `X-Idempotency-Mismatch: true`: the caller reused an idempotency key with a different body; the returned response is still the first response.
- Imported files appear in normal library list: stop rollout; `source_channel='external_facade'` hiding has regressed.
