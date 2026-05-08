# External Skill Facade V0 PR5 Operations Notes

Status: PR5 hardening notes for first external-user readiness.

## Scope

This note covers only V0 operations:

- admin inspect and manual repair for external facade runs;
- orphan cleanup for files staged under `EXTERNAL_ARTIFACT_ROOT`;
- deployment process list for the local-FS bridge used by V0;
- a sandbox smoke script.

It does not add tenant-facing admin UI, webhooks, usage billing, rate limits, conformance harnesses, outbox publishing, or multi-worker leases.

## Shared Artifact Root

`EXTERNAL_ARTIFACT_ROOT` defaults to `${STORAGE_ROOT}/external`.

The directory must be on storage visible to:

- the FastAPI process that accepts external uploads;
- the external facade worker process;
- the review worker process when `case_review_pdf` imports/copies PDFs into internal files;
- any admin process that runs the artifact janitor.

For V0, storage keys are relative to `EXTERNAL_ARTIFACT_ROOT`, for example:

```text
runs/{tenant_id}/{external_run_id}/{artifact_id}
```

Do not configure `EXTERNAL_ARTIFACT_ROOT=${STORAGE_ROOT}` unless all cleanup and operator paths are reviewed for the changed prefix.

## Process Lists

### Copy/Import Bridge

This is the current PR4 bridge for `case_review_pdf`:

```bash
docker-compose up -d              # PostgreSQL, Redis, Qdrant
cd backend && source .venv/bin/activate
uvicorn app.main:app --reload
python -m app.external.worker     # external facade worker
arq app.worker.WorkerSettings     # review worker
```

The external worker reads the staged artifact under `EXTERNAL_ARTIFACT_ROOT`, imports it into the internal `files` table with `source_channel='external_facade'`, then calls the narrow review helper.

### Narrow Helper Bridge

The review helper is still required for `case_review_pdf` because it computes KB scope as:

```text
INTERSECT(exposure.kb_doc_ids, resolve_readable_doc_ids(facade_user))
```

and writes `review_runs.external_run_id` in the same transaction that inserts the internal review row.

The helper does not remove the need for the copy/import bridge in V0, because the internal review pipeline still expects an internal `files.file_id`.

## Admin Inspect And Repair

Use the dedicated admin path. Do not add query flags to normal internal lists.

```bash
API=http://127.0.0.1:8000/api/v1
ADMIN_AUTH="Authorization: Bearer ${ADMIN_TOKEN}"

curl -sS -H "$ADMIN_AUTH" \
  "$API/admin/external/skill-runs/${EXTERNAL_RUN_ID}" | jq .

curl -sS -X POST -H "$ADMIN_AUTH" -H 'Content-Type: application/json' \
  -d '{"reason":"operator verified the internal run cannot be recovered"}' \
  "$API/admin/external/skill-runs/${EXTERNAL_RUN_ID}/fail" | jq .

curl -sS -X POST -H "$ADMIN_AUTH" -H 'Content-Type: application/json' \
  -d '{"confirm":true}' \
  "$API/admin/external/skill-runs/${EXTERNAL_RUN_ID}/retry" | jq .
```

Retry is intentionally narrow:

- only `failed` or `cancelled` external runs can be retried;
- retry is rejected when `internal_run_ref_json` is present;
- retry is rejected when `review_runs.external_run_id` or `general_runs.external_run_id` already points at the external run.
- retry deletes stale `external_idempotency_keys` rows for the run so a client cannot replay the old terminal create response after an admin reset.

If an admin fail races with worker submit, the safe failure shape is:

```text
external_skill_runs.status = 'failed'
external_skill_runs.internal_run_ref_json IS NULL
review_runs.external_run_id = external_skill_runs.external_run_id
# or the equivalent general adapter shape:
general_runs.external_run_id = external_skill_runs.external_run_id
```

Do not retry that run until the internal row is manually reviewed. The default
retry endpoint will reject it because the reverse link exists. The operator
should inspect the internal run first, then either keep the external run failed
or perform a supervised SQL repair that clears the reverse link only after the
internal run is known to be disposable.

## Artifact Janitor

Dry-run first:

```bash
curl -sS -X POST -H "$ADMIN_AUTH" -H 'Content-Type: application/json' \
  -d '{"dry_run":true,"part_max_age_seconds":21600,"orphan_max_age_seconds":86400}' \
  "$API/admin/external/artifacts/janitor" | jq .
```

Then delete candidates:

```bash
curl -sS -X POST -H "$ADMIN_AUTH" -H 'Content-Type: application/json' \
  -d '{"dry_run":false,"part_max_age_seconds":21600,"orphan_max_age_seconds":86400}' \
  "$API/admin/external/artifacts/janitor" | jq .
```

The janitor:

- deletes stale `.part` files older than `part_max_age_seconds`;
- deletes final files older than `orphan_max_age_seconds` only when their relative storage key is absent from `external_run_artifacts`;
- never deletes files whose storage key is still recorded in `external_run_artifacts`.

## Sandbox Smoke

Prerequisites:

- an active external tenant;
- an active external API key;
- a sandbox-enabled exposure such as `general_json_skill.v1` or `case_review_pdf.v1`;
- the facade worker process running.

List exposed skills:

```bash
API=http://127.0.0.1:8000/api/v1
EXTERNAL_AUTH="Authorization: Bearer ${EXTERNAL_API_KEY}"

curl -sS -H "$EXTERNAL_AUTH" "$API/external/skills" | jq .
```

Create a JSON run:

```bash
curl -sS -X POST -H "$EXTERNAL_AUTH" \
  -H "Idempotency-Key: smoke-$(date +%s)" \
  -H 'Content-Type: application/json' \
  -d '{
    "external_skill_id":"general_json_skill.v1",
    "input":{"question":"smoke test"},
    "options":{"mode":"sandbox"}
  }' \
  "$API/external/skill-runs" | tee /tmp/external-run.json | jq .

EXTERNAL_RUN_ID=$(jq -r .external_run_id /tmp/external-run.json)
curl -sS -H "$EXTERNAL_AUTH" "$API/external/skill-runs/$EXTERNAL_RUN_ID" | jq .
```

Create a PDF review run:

```bash
REQUEST_JSON='{
  "external_skill_id":"case_review_pdf.v1",
  "input":{
    "case_name":"smoke case",
    "patient_id_masked":"smoke-patient"
  },
  "options":{"mode":"sandbox"}
}'

curl -sS -X POST -H "$EXTERNAL_AUTH" \
  -H "Idempotency-Key: pdf-smoke-$(date +%s)" \
  -F "request=$REQUEST_JSON" \
  -F "case=@/path/to/smoke.pdf;type=application/pdf" \
  "$API/external/skill-runs" | tee /tmp/external-pdf-run.json | jq .
```

If a smoke run stalls, inspect it through:

```bash
curl -sS -H "$ADMIN_AUTH" \
  "$API/admin/external/skill-runs/${EXTERNAL_RUN_ID}" | jq .
```
