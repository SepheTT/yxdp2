# External Skill Facade V0 Plan

Date: 2026-05-08

Status: Draft V0.5 reset — post Round-19 review fixes; PR0 spike ready. This plan intentionally replaces the heavier `external-skill-platform-v0-plan-2026-05-05.md` for the first implementation slice.

## 0. Why This Reset Exists

The previous platform plan was directionally useful, but it tried to solve too many platform problems before the product has proven the simpler need:

> Let an external system call a selected internal skill through HTTP and poll for a stable result.

This V0 is a thin facade, not a full external execution platform.

The goal is to validate:

- external API key auth works;
- admins can expose selected internal skills under stable `external_skill_id`s;
- external clients can create a run and later fetch status/result;
- at least one real clinical skill can be called externally;
- at least one non-case-review skill shape can also be called, proving the facade is not hardcoded to case review.

## 1. Non-Goals

V0 explicitly does not implement:

- queue outbox / three-phase publish / Redis enqueue recovery;
- strong running-job cancellation;
- quota, billing, refund, settlement, usage export;
- tenant self-service;
- webhooks;
- conformance harness;
- external marketplace / plugin SDK;
- multi-replica local file storage without a shared volume;
- full admin UI.

Those are valid future platform features, but they should not block proving the external HTTP facade.

## 2. V0 Decisions

### D0. PR0 Bridge Spike Before Schema Freeze

PR1 must not start until a short PR0 spike proves how the facade calls the two existing internal runtimes.

PR0 deliverable: `tasks/spike-external-skill-facade-internal-bridge-2026-05-09.md`.

The spike must answer, with current code references:

- whether V0 uses one `external_facade` system user or one synthetic facade user per external tenant;
- how facade users are represented in the existing `users` and `skill_installs` gates;
- how `case_review_pdf` turns an external PDF artifact into a `file_id` accepted by the review runtime;
- the final `submit_external_review(...)` helper signature and behavior-difference table versus `create_review_queued(...)`, including safe KB allowlist injection and same-transaction `review_runs.external_run_id` writes;
- the actual `submit_external_review(...)` code-path overlap with `create_review_queued(...)`, including which fields or insert blocks it reuses and where it deliberately diverges for KB scope and reverse-link writes;
- how `general_json_skill` calls the internal general runtime safely, either by direct call or a narrow helper;
- how external review runs get a safe KB scope without accidentally granting admin-wide KB access;
- how `source_channel='external_facade'` rows are hidden from default library/admin file listings;
- how facade-created `review_runs`, `general_runs`, and unified skill-run list entries are hidden from default admin lists;
- enumerate every current `production_skill_runs_view` / `skill_runs_view` consumer and prove it reaches a filtered list service or an explicit facade-inspect path;
- whether `review_runs.external_run_id` and `general_runs.external_run_id` columns are added, or a helper gives equivalent indexed reverse lookup;
- how `external_run_id` is written into internal runtime metadata for orphan recovery;
- if PR0 selects `general_json_skill` queued-cancel CAS, the paired `_run_task` guard required so the executor cannot overwrite a CAS-cancelled queued row.

Until PR0 closes, PR1 schema is not frozen.

Last revised: 2026-05-08, Round-19 fixes applied.

### D1. Use Postgres As The Thin Facade Queue

`external_skill_runs` is the source of truth. A small worker loop claims `accepted` rows from Postgres and calls the selected adapter.

Do not add a separate enqueue outbox in V0.

Rationale: the product does not yet need exactly-once publish semantics. Removing Redis/arq from the external facade eliminates the hardest state-machine class from V0.

### D2. Reuse Existing Internal Runtime Entrypoints Only After PR0 Proves The Contract

Adapters should reuse existing internal services where practical, but not by bypassing facade-specific security contracts:

- `case_review_pdf` must use a narrow internal helper such as `submit_external_review(...)`; direct `create_review_queued(...)` is not acceptable for V0 because it overwrites KB visibility scope internally.
- `general_json_skill` can bridge to `general_task_service.create_general_task(...)` / `get_general_task(...)`.
- The external facade never exposes `review_run_id`, `general_run_id`, `case_id`, or `GraphState` to external callers.

Existing internal runtimes may still use their current async mechanisms, including arq or thread executors. V0 only avoids adding a second, external-facing queue correctness layer.

Current-code caution: these entrypoints are not clean external APIs. They check internal files, users, installs, KB visibility, and feature flags. PR0 must prove the facade can satisfy those gates safely for `general_json_skill`; for `case_review_pdf`, PR0 must specify the required helper rather than calling the existing public review entrypoint directly.

Facade users must be real rows in `users`, not missing IDs. The existing review path defaults unknown non-system users to admin-like KB visibility, so PR0 must prove the facade user role/department prevents broad KB access.

### D3. Keep Lifecycle Small

Public statuses:

- `accepted`: external run is durable, not yet submitted to the internal runtime.
- `running`: adapter has claimed the run or submitted an internal run.
- `succeeded`: adapter projected a public `result`.
- `failed`: run failed, with stable `error.code`.
- `cancelled`: run was cancelled before adapter work started, or internal runtime confirmed cancellation.

No public `queued`, `enqueueing`, `publishing`, `cancelling`, `quarantined`, or `failed_drain_timeout` in V0.

### D4. Cancellation Is Honest And Limited

V0 guarantees only:

- `accepted -> cancelled` before worker claim.

For `running`:

- API writes `cancel_requested_at` and returns current run state;
- adapter may make a best-effort internal abort if an existing internal runtime supports it;
- V0 does not promise the underlying LLM/LangGraph call stops immediately;
- terminal status may still become `succeeded` or `failed` if the internal runtime already completed.

Adapter-level honesty:

- `case_review_pdf`: `accepted` cancel is guaranteed; running DB-state and compute cancellation are best-effort because the existing review route can request cancel/abort queued review jobs but cannot prove every in-flight node has stopped.
- `general_json_skill`: `accepted` cancel is guaranteed. Running DB-state cancellation is best-effort using the existing guarded terminal-update pattern; running compute cancellation is `none` in V0 because the background thread is not stopped.

This is intentionally less ambitious than a platform-grade cancellation system.

### D5. Local Files Require One Shared Root

V0 uses local filesystem artifacts. `EXTERNAL_ARTIFACT_ROOT` defaults to `${STORAGE_ROOT}/external`.

Every process that may write, read, or clean external artifacts must see the same absolute path.

If PR0 keeps the default copy/import bridge, the minimum shared `EXTERNAL_ARTIFACT_ROOT` set is:

- all FastAPI replicas that accept external upload requests;
- `python -m app.external.worker`;
- the external artifact cleanup job.

If PR0 chooses the narrow helper path that passes external artifact paths into the review workflow, also mount the same root for:

- review arq workers;
- scheduled workers or janitors that inspect review outputs.

Supported V0 deployment:

- single host; or
- containers sharing the same persistent volume.

Unsupported in V0:

- FastAPI writes files on host A while worker reads on host B without shared storage.

S3/OSS artifact storage is V1.

### D6. Idempotency Is Key-Only

V0 requires `Idempotency-Key` on create.

Rules:

- scope is `(api_key_id, idempotency_key)`;
- same key + same `external_skill_id` returns cached create response;
- same key + different `external_skill_id` returns `409 CONFLICT_SKILL_MISMATCH`;
- no body hash comparison in V0;
- no reservation state machine.

Concurrent same-key POSTs may both stage local files before one loses the unique constraint. The losing request cleans up best-effort; a janitor removes leftovers.

`idempotent_replay=true` exactly means the request returned a previously stored `external_idempotency_keys.response_json`, including the loser of a concurrent same-key insert race after it re-reads the winning row.

## 3. External Interaction Flow

### 3.1 Create

```text
External client
  -> POST /api/v1/external/skill-runs
  -> auth API key
  -> resolve external_skill_id to active exposure
  -> validate request schema and file policy
  -> stage files under external artifact root
  -> INSERT external_skill_runs(status='accepted')
  -> INSERT external_idempotency_keys(response_json)
  -> INSERT external_run_artifacts
  -> return 202 accepted
```

POST does not wait for the internal skill runtime.

### 3.2 Worker

```text
external_facade_worker loop
  -> claim one accepted run with FOR UPDATE SKIP LOCKED
  -> status accepted -> running
  -> adapter.submit_or_run(...)
  -> store internal_run_ref_json
  -> poll/project internal result, or finish synchronously
  -> status succeeded/failed/cancelled
```

The first V0 worker can be a simple long-running Python process:

```bash
python -m app.external.worker
```

It can later be moved into arq or another scheduler, but V0 should not depend on arq publish hooks.

### 3.3 Get

```text
External client
  -> GET /api/v1/external/skill-runs/{external_run_id}
  -> auth tenant ownership
  -> return status, result, error, timestamps
```

GET is read-only in V0. It does not call adapter `sync_status`; the worker sync pass is responsible for terminal projection.

### 3.4 Cancel

```text
External client
  -> POST /api/v1/external/skill-runs/{external_run_id}/cancel
```

Rules:

- `accepted`: CAS to `cancelled`, write `completed_at = NOW()`, guaranteed no adapter starts.
- `running`: set `cancel_requested_at`; adapter-specific cancel attempt; no hard guarantee.
- terminal: no-op, return current state.

The facade service writes `external_skill_runs.cancel_requested_at` first, then calls `adapter.request_cancel(...)`. The adapter owns only internal-side cancellation attempts, such as writing `general_runs.cancel_requested_at` or calling an internal review cancel helper.

If `adapter.request_cancel(...)` raises, the facade logs the exception, leaves `external_skill_runs.cancel_requested_at` set, and returns the current run state with HTTP 200. Cancel is best-effort under D4; adapter exceptions must not surface as public 5xx responses.

## 4. API Contract

All endpoints live under `/api/v1/external`.

### 4.1 List Skills

`GET /skills`

Returns active exposures visible to the API key tenant.

Response:

```json
{
  "skills": [
    {
      "external_skill_id": "case_review_pdf.v1",
      "display_name": "Case Review PDF",
      "adapter_kind": "case_review_pdf",
      "input_schema": {},
      "output_schema": {},
      "file_policy": {
        "max_files": 1,
        "allowed_content_types": ["application/pdf"]
      },
      "modes": ["production", "sandbox"],
      "cancel_guarantee": {
        "accepted": "guaranteed",
        "running_db_state": "best_effort",
        "running_compute": "best_effort"
      }
    }
  ]
}
```

### 4.2 Create Run

`POST /skill-runs`

Headers:

- `Authorization: Bearer <external_api_key>`
- `Idempotency-Key: <key>` required

JSON request for JSON skills:

```json
{
  "external_skill_id": "general_json_skill.v1",
  "input": {
    "question": "Summarize this medication rule."
  },
  "options": {
    "mode": "sandbox",
    "client_reference_id": "client-123"
  }
}
```

Multipart request for file skills:

- `request`: JSON envelope;
- file parts referenced by `client_file_id`.

Success:

```json
{
  "external_run_id": "ext_run_...",
  "external_skill_id": "case_review_pdf.v1",
  "status": "accepted",
  "idempotent_replay": false,
  "created_at": "2026-05-08T00:00:00Z"
}
```

### 4.3 Get Run

`GET /skill-runs/{external_run_id}`

`external_run_id` route parameters must be validated as UUIDs before DB lookup.

Response:

```json
{
  "external_run_id": "ext_run_...",
  "external_skill_id": "case_review_pdf.v1",
  "status": "succeeded",
  "result": {},
  "error": null,
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "best_effort"
  },
  "created_at": "...",
  "started_at": "...",
  "completed_at": "..."
}
```

No top-level usage field in V0.

GET also returns the same `cancel_guarantee` object shown by `GET /skills`, computed from the run's adapter kind and the PR0-verified implementation behavior.

### 4.4 Cancel

`POST /skill-runs/{external_run_id}/cancel`

`external_run_id` route parameters must be validated as UUIDs before DB lookup.

Response:

```json
{
  "external_run_id": "ext_run_...",
  "status": "cancelled",
  "cancel_guarantee": {
    "accepted": "guaranteed",
    "running_db_state": "best_effort",
    "running_compute": "best_effort"
  }
}
```

For running runs, `cancel_guarantee` depends on the adapter.

For adapters without a real compute cancel path, `running_compute` is `none`. The adapter may still move the facade-visible DB state to `cancelled` if the internal table uses guarded terminal updates that will not later overwrite the cancellation.

If the run is already terminal, cancel is a no-op and the response must include the same public fields as `GET /skill-runs/{external_run_id}`: `status`, `result`, `error`, timestamps, and `cancel_guarantee`.

### 4.5 Error Codes

V0 public error codes:

- `UNAUTHORIZED`: missing or invalid API key.
- `TENANT_SUSPENDED`: API key tenant is not active.
- `EXPOSURE_NOT_FOUND`: no active exposure for `external_skill_id`.
- `RUN_NOT_FOUND`: no run exists for the requested `external_run_id` under this tenant.
- `MODE_NOT_ALLOWED`: requested mode is not allowed by the API key.
- `REQUEST_VALIDATION_FAILED`: JSON schema, multipart, file count, content type, or size check failed.
- `CONFLICT_SKILL_MISMATCH`: same `Idempotency-Key` was already used for another `external_skill_id`.
- `INTERNAL_SUBMIT_FAILED`: adapter could not submit to the internal runtime.
- `INTERNAL_RUN_FAILED`: internal runtime failed.
- `INTERNAL_RUN_BLOCKED`: internal review blocked without a public successful result.
- `EXTERNAL_WORKER_LOST`: facade worker heartbeat became stale before terminal projection.
- `UNKNOWN_ADAPTER_KIND`: run references an adapter not available in the V0 registry.
- `INCONSISTENT_INTERNAL_REF`: facade forward reference and internal reverse reference disagree and require admin repair.

`EXTERNAL_WORKER_LOST` is a terminal V0 failure. A client must use a new `Idempotency-Key` to retry; the original idempotency key continues to replay the original failed external run.

## 5. Data Model

PR1 should add only these tables.

### 5.1 `external_tenants`

- `tenant_id` UUID primary key
- `name`
- `status`: `active`, `suspended`
- `created_at`, `updated_at`

No quota columns in V0.

### 5.2 `external_api_keys`

- `api_key_id` UUID primary key
- `tenant_id`
- `key_hash`
- `key_prefix`
- `status`: `active`, `revoked`
- `scopes_json`; reserved for V1 scope enforcement and not enforced by PR2.
- `allowed_modes_json`, usually exactly one of `["production"]` or `["sandbox"]`
- `created_at`, `revoked_at`, `last_used_at`

### 5.3 `external_skill_exposures`

- `exposure_id` UUID primary key
- `tenant_id` nullable; null means global exposure
- `external_skill_id` stable public ID, e.g. `case_review_pdf.v1`
- `display_name`
- `skill_id`
- `skill_version_id`
- `adapter_kind`: `case_review_pdf`, `general_json_skill`
- `status`: `draft`, `active`, `disabled`, `archived`
- `input_schema_json`
- `output_schema_json`
- `file_policy_json`
- `runtime_options_json`
- `created_by`, `created_at`, `updated_at`

Constraints:

- unique `(tenant_id, external_skill_id)`;
- unique global `external_skill_id` where `tenant_id IS NULL`;
- `skill_version_id` is pinned. No implicit latest in V0.

Changing schema, adapter kind, or pinned skill version should create a new `external_skill_id` such as `.v2`. In-place compatible upgrade is V1.

`adapter_kind` should be stored as text plus service-layer allowlist, not a Postgres enum. Active exposure creation must reject adapter kinds not registered in the deployed facade. This lets PR3 ship `general_json_skill` first and PR4 add `case_review_pdf` without a schema migration.

`external_skill_id` format in V0: `^[a-z0-9_]+\\.v[0-9]+$`, max 64 chars.

`runtime_options_json` is a facade-owned allowlist, not a raw internal runtime passthrough.

Exposure-config-only keys, set by internal admin:

- `strict_mode`
- `selected_skill_ids`
- `strict_high_risk_gate`
- `allow_case_only`

Deferred until PR0 helper spec:

- `kb_doc_ids`

Request-overridable keys, set by external caller per run:

- `evidence_detail_level`: `brief` or `full`

Keys beginning with `_` are forbidden in exposure config and external requests.

`selected_skill_ids` and `kb_doc_ids` are never accepted from external requests. The adapter translates exposure config into the internal request shape. For `case_review_pdf`, `selected_skill_ids` is the source of truth; the helper derives `review_types` from the selected skills and fails fast if that derivation is impossible. Internal `_facade_external_run_id`, `_user_id`, `_accessible_kb_doc_ids`, and similar underscore keys may be injected by facade code only.

### 5.4 `external_skill_runs`

- `external_run_id` UUID primary key
- `tenant_id`
- `api_key_id`
- `exposure_id`
- `external_skill_id`
- `skill_id`
- `skill_version_id`
- `adapter_kind`
- `status`: `accepted`, `running`, `succeeded`, `failed`, `cancelled`
- `mode`: `production`, `sandbox`
- `idempotency_key`
- `request_json`
- `result_json`
- `error_json`
- `internal_run_ref_json`
- `adapter_trace_json`
- `facade_user_id`
- `cancel_requested_at`, `cancel_reason`
- `cancel_reason` is internally set by facade/admin/adapter code; the V0 external cancel API does not accept a request body.
- `worker_id`, `worker_claimed_at`, `worker_heartbeat_at`, `worker_attempts`
- `created_at`, `started_at`, `completed_at`, `updated_at`

Indexes:

- `(tenant_id, created_at DESC)`
- `(tenant_id, external_run_id)`
- `(status, created_at)` for worker claim
- `(exposure_id, status)`

### 5.5 `external_idempotency_keys`

- `api_key_id`
- `idempotency_key`
- `external_skill_id`
- `external_run_id`
- `response_json`
- `created_at`
- unique `(api_key_id, idempotency_key)`

No `reserved`, `committed`, or `failed` states.

### 5.6 `external_run_artifacts`

- `artifact_id` UUID primary key
- `external_run_id`
- `tenant_id`
- `artifact_kind`: `input`, `output`, `debug`
- `role`
- `client_file_id`
- `display_name`
- `content_type`
- `size_bytes`
- `sha256`
- `storage_key`
- `created_at`, `deleted_at`
- `deleted_at` is reserved for V1 retention cleanup and is not written by V0 paths.

Rules:

- `storage_key` uses server-generated artifact ID:
  `runs/{tenant_id}/{external_run_id}/{artifact_id}`.
- `storage_key` is relative to `EXTERNAL_ARTIFACT_ROOT`, which defaults to `${STORAGE_ROOT}/external`.
- `client_file_id` never appears in filesystem paths.
- all path operations use `safe_join(root, *parts)` and realpath containment.
- upload writes to `{artifact_id}.part` first and atomically renames to the final `storage_key` only after the file hash and size checks pass.
- unique `(external_run_id, client_file_id)` where non-null.

### 5.7 Internal Compatibility Columns

PR1 should add these narrowly scoped nullable columns to existing internal tables unless PR0 documents an equally indexed replacement:

- `review_runs.external_run_id` nullable, indexed, unique where non-null;
- `general_runs.external_run_id` nullable, indexed, unique where non-null.

These columns exist only for reverse lookup and orphan repair. They do not make internal IDs public. If PR0 rejects these columns, it must document an equally indexed reverse-lookup strategy; JSON text scans are not acceptable as the only repair path.

When selected, these columns must be written in the same database transaction that inserts the internal run row. A post-insert `UPDATE` is not sufficient because the facade worker can crash after the internal run exists but before the reverse link is written.

If PR0 keeps the internal `files` copy/import bridge, PR1 must also ensure `files.source_channel='external_facade'` is hidden from default file listings and admin library views unless an explicit external-facade inspection path is used.

PR1 must also define default hiding rules for facade-created internal runs:

- default `list_reviews` / review admin views exclude rows with `review_runs.external_run_id IS NOT NULL`;
- default `list_general_tasks` and unified skill-run admin views exclude rows with `general_runs.external_run_id IS NOT NULL`;
- explicit facade admin inspect endpoints may include them by `external_run_id` or tenant.

V0 chooses service/query-level filtering rather than rebuilding `production_skill_runs_view` or `skill_runs_view`. The unified skill-run list already joins `review_runs` and `general_runs`; its default query must add a facade-hide predicate such as:

```sql
AND COALESCE(rr.external_run_id, gr.external_run_id) IS NULL
```

Review and general list services should add the equivalent table-local predicates. Do not rely on admin read policies to hide facade-created rows, because current admin access policies are intentionally broad. Facade troubleshooting should use a dedicated admin path such as `/api/v1/admin/external/skill-runs`, not a casual query flag on the normal internal lists.

PR0 must produce a consumer-intent table for every current `production_skill_runs_view` / `skill_runs_view` consumer:

Example shape only — PR0 must enumerate one row per actual consumer file:line, not just one row per intent category.

| Consumer | Intent | Default facade behavior |
| --- | --- | --- |
| unified skill-run list | list | exclude facade-created rows |
| internal get-by-id / admin inspect | get-by-id | include only through explicit facade inspect path |
| artifact or audit lookup | support query | PR0 must classify include/exclude before PR1 |

PR1 must add a cheap regression test that greps for `production_skill_runs_view` / `skill_runs_view` consumers and compares them with the PR0 roster. New consumers must be classified before tests pass.

## 6. Worker Claim Algorithm

V0 assumes a single facade worker process. The claim query still uses row locks, but PR3 must not introduce multi-replica lease coordination or make correctness depend on multiple workers.

Claim SQL:

```sql
WITH candidate AS (
  SELECT external_run_id
  FROM external_skill_runs
  WHERE status = 'accepted'
  ORDER BY created_at ASC
  LIMIT 1
  FOR UPDATE SKIP LOCKED
)
UPDATE external_skill_runs r
SET status = 'running',
    started_at = COALESCE(started_at, NOW()),
    worker_id = %s,
    worker_claimed_at = NOW(),
    worker_heartbeat_at = NOW(),
    worker_attempts = worker_attempts + 1
FROM candidate
WHERE r.external_run_id = candidate.external_run_id
RETURNING r.*;
```

If the worker crashes after claiming:

- V0 does not try to prove exactly-once recovery.
- After startup reconcile fails to find an internal reverse link, admin can mark stale `running` without `internal_run_ref_json` as failed or retry.
- A basic stale-running janitor may mark `running` rows older than a configured threshold as `failed` with `error.code='EXTERNAL_WORKER_LOST'`.

This is intentionally simpler than a queue outbox. It trades perfect recovery for fast implementation and clear failure.

### 6.1 Worker Loop Shape

The V0 worker has two recurring passes plus one startup reconcile:

1. Claim `accepted` rows and call `adapter.submit_or_run(...)`.
2. Scan `running` rows with `internal_run_ref_json IS NOT NULL` and call `adapter.sync_status(...)`.
3. On startup, reconcile forward and reverse internal-run references.

The worker does not hold a DB transaction while an internal review or general task runs. It updates `worker_heartbeat_at` on each sync attempt.

Worker sync pass is the source of truth for terminal projection. GET reads the latest external row and does not call `sync_status` in V0. This keeps GET side-effect-free and avoids client polling frequency becoming the runtime synchronization mechanism.

Default polling:

- scan interval: 5 seconds in dev, configurable in prod;
- per-pass limit: small bounded batch, e.g. 20 rows;
- stale threshold: PR0 pins per-adapter values; 2 hours is only a development placeholder until that spike lands.

PR3 must ship `janitor_cleanup_stale_external_runs(...)` and call it from FastAPI startup and worker startup. Exact threshold inputs are pinned by PR0 per adapter; PR3 must not hardcode a single global stale threshold. This mirrors the existing review/general stale-run janitors and must not wait until PR5.

The stale janitor distinguishes facade-worker loss from internal-runtime delay:

- if the external worker sync loop is still updating `worker_heartbeat_at`, do not mark `EXTERNAL_WORKER_LOST` merely because the internal review remains `enqueueing`, `queued`, or `running`;
- use `EXTERNAL_WORKER_LOST` only when the facade worker heartbeat itself is stale.

Startup reconcile must cover both directions:

- external row is `running`, `internal_run_ref_json IS NULL`, and an internal `review_runs.external_run_id` or `general_runs.external_run_id` row exists: repair `internal_run_ref_json`;
- `internal_run_ref_json` exists but the matching internal row lacks the reverse `external_run_id`: repair the reverse link only if ownership/facade-user checks match; otherwise mark the external row failed with `error.code='INCONSISTENT_INTERNAL_REF'` and page/admin-alert;
- a reverse `external_run_id` exists while the external row is still `accepted` or already terminal: do not continue the adapter; mark/report `INCONSISTENT_INTERNAL_REF` for admin repair.

### 6.2 Internal Status Mapping

External status is deliberately smaller than internal status.

`case_review_pdf` mapping:

| Internal `review_runs.status` | External status | Notes |
| --- | --- | --- |
| `enqueueing`, `queued`, `running` | `running` | The facade has already submitted to internal review runtime. |
| `success` | `succeeded` | Project report/findings/evidence. |
| `partial_failed` | `failed` | Use `error.code='INTERNAL_RUN_FAILED'` and include safe partial context only for admin inspect. |
| `blocked` | `failed` | Use `error.code='INTERNAL_RUN_BLOCKED'`; do not expose internal GraphState. |
| `failed` | `failed` | Use stable public error code and safe message. |
| `cancelled` | `cancelled` | Internal runtime confirmed cancellation. |

`general_json_skill` mapping:

| Internal `general_runs.status` | External status | Notes |
| --- | --- | --- |
| `queued`, `running` | `running` | External worker already submitted the internal task. |
| `success` | `succeeded` | Project public output only. |
| `failed` | `failed` | Use `error.code='INTERNAL_RUN_FAILED'`. |
| `cancelled` | `cancelled` | Facade may force DB terminal cancellation through the guarded-update pattern; compute may still continue. |

## 7. Adapter Contract

```python
class ExternalSkillAdapter:
    adapter_kind: str

    def validate_request(self, exposure, request, files) -> ValidatedInput:
        ...

    def stage_inputs(self, validated, *, tenant_id, external_run_id) -> list[ArtifactRef]:
        ...

    def submit_or_run(self, conn, run_row, artifacts) -> AdapterRunRef | AdapterTerminalResult:
        ...

    def sync_status(self, conn, run_row) -> AdapterStatus:
        ...

    def project_result(self, conn, run_row, adapter_status) -> dict:
        ...

    def request_cancel(self, conn, run_row) -> CancelAttempt:
        ...
```

Rules:

- Adapter does not own API key auth.
- Adapter does not own idempotency.
- Adapter does not mutate external lifecycle except through facade service helpers.
- Adapter may create internal `review_runs`, `general_runs`, internal files, or cases as needed.
- Adapter must write `internal_run_ref_json` as soon as it creates an internal run.
- Adapter must write the §5.7 reverse link, such as `review_runs.external_run_id` or `general_runs.external_run_id`, in the same transaction that creates the internal run. Passing `_facade_external_run_id` through internal runtime options is allowed for traceability, but it is not a substitute for the indexed reverse link.
- Adapter projection is the only place internal result becomes public `result_json`.

## 8. First Two Adapters

### 8.1 `case_review_pdf`

Purpose: expose the existing evidence-constrained medication review flow.

Input:

- one PDF file, role `case_pdf`;
- optional `patient_context`;
- optional `client_reference_id`.

Internal strategy:

- stage PDF as `external_run_artifacts`;
- adapter creates or bridges to internal case/file records needed by the review runtime;
- call existing case review runtime;
- store `internal_run_ref_json = { "kind": "review_run", "run_id": "..." }`;
- `sync_status` maps internal review terminal state to external terminal state;
- `project_result` maps report/findings/evidence into public output schema.

V0 review helper contract:

- `case_review_pdf` must use `submit_external_review(...)` or an equivalent narrow helper;
- PR0 must publish the final helper signature before PR1 schema freeze. The authoritative signature is defined in `tasks/spike-external-skill-facade-internal-bridge-2026-05-09.md` §5; this section is only a summary.

```python
async def submit_external_review(
    conn,
    *,
    tenant_id: str,
    facade_user_id: str,
    external_run_id: str,
    exposure_id: str,
    selected_skill_ids: list[str],
    kb_doc_ids: list[str],
    artifact_file_id: str,
    artifact_id: str,
    mode: str,
    idempotency_key: str | None,
    request_options: dict,
) -> AdapterRunRef:
    ...
```

- before calling the helper, the adapter copies/imports the external PDF artifact into the existing internal `files` table as a private implementation record and passes the resulting `file_id` as `artifact_file_id`;
- set `files.owner_user_id = external_skill_runs.facade_user_id`;
- set `files.source_channel = 'external_facade'`;
- keep `files.visibility_scope = 'user'` unless PR0 proves a safer existing value;
- computes `_accessible_kb_doc_ids` as an intersection of the configured exposure KB allowlist and the facade user's actual readable documents;
- writes `review_runs.external_run_id` in the same transaction that inserts `review_runs`;
- passes `artifact_file_id` to the review runtime;
- keep `external_run_artifacts` as the external source of truth.

The helper must document its behavior differences versus `create_review_queued(...)`: it accepts already-staged external artifacts, injects facade-safe KB scope, writes the reverse external link atomically, and does not expose or trust caller-supplied internal file IDs.

PR0 must also publish a helper error classification table. V0 should prefer mapping bridge validation failures to existing public error codes instead of expanding the public API surface late in PR4:

| Helper condition | Public code |
| --- | --- |
| facade user missing, admin, or not allowed | `INTERNAL_SUBMIT_FAILED` |
| `kb_doc_ids` outside facade-readable scope | `INTERNAL_SUBMIT_FAILED` |
| artifact missing or hash/size mismatch | `INTERNAL_SUBMIT_FAILED` |
| selected skill/version unavailable | `INTERNAL_SUBMIT_FAILED` |
| selected skills cannot derive compatible `review_types` | `INTERNAL_SUBMIT_FAILED` |
| unexpected internal exception | `INTERNAL_SUBMIT_FAILED` |

The public `error.message` should be safe and non-PII; admin inspect may retain the internal exception class and stack trace.

Required isolation for this bridge:

- default `/library/files` and admin file listings must exclude `source_channel='external_facade'`;
- external facade files may appear only in an explicit admin inspect path for a specific `external_run_id` or tenant;
- the spike must audit every current endpoint that lists `files`, not just the main library page.

If PR0 proves the internal `files` copy/import path is unsafe or too leaky, the helper must consume external artifacts without inserting external PDF rows into `files`. That alternate helper must be specified before PR1 schema freeze if it needs any schema changes.

Do not treat the existing `files` table as the external ownership boundary in V0.

Invariant:

- non-`insufficient_info` findings without evidence remain blocked.

V0 does not expose:

- raw `GraphState`;
- internal `review_run_id`;
- internal file IDs;
- private KB IDs unless already part of public evidence citation.

### 8.2 `general_json_skill`

Purpose: prove the facade is not case-review-specific.

Input:

- JSON object validated by exposure `input_schema_json`;
- files rejected in V0 unless explicitly enabled later.

Internal strategy:

- call `create_general_task` only after PR0 confirms one same-transaction reverse-link strategy:
  - extend `create_general_task` to accept `external_run_id` and write `general_runs.external_run_id` in the same insert transaction;
  - wrap the general submission in a narrow `submit_external_general_task(...)` helper that owns the same transaction; or
  - decline the `general_runs.external_run_id` column and document an equally indexed reverse-lookup strategy under §5.7.
- post-insert `UPDATE general_runs SET external_run_id = ...` is forbidden even when the facade worker owns both statements;
- store `internal_run_ref_json = { "kind": "general_run", "run_id": "..." }`;
- `sync_status` maps `general_runs` status/output to external status/result.

V0 caveats:

- PR0 must prove that the facade user can satisfy `create_general_task` gates, including `skill_installs`, published version, feature flag, and runtime file checks.
- If direct reuse requires admin privileges, prefer a narrow helper over running the facade as admin.
- Running DB-state cancel is best-effort in V0 using the existing guarded terminal-update pattern.
- Facade cancel for `general_json_skill` must write `general_runs.cancel_requested_at = NOW()` whenever an internal general run exists.
- If the internal `general_runs.status` is `running`, use the existing guarded terminal-update pattern to mark it terminal `cancelled`.
- If the internal `general_runs.status` is still `queued`, PR0 must choose one of two behaviors before PR3: either add a narrow `queued -> cancelled` CAS, or document that queued general tasks may still be picked up by the existing executor because it does not currently honor `cancel_requested_at` before moving to `running`.
- If PR0 selects the `queued -> cancelled` CAS path, it must also patch the start of `_run_task` in `general_task_service.py` so its first `queued -> running` update includes `AND status = 'queued'`. Without that paired guard, the executor can overwrite a CAS-cancelled queued row back to `running`.
- If that guarded `_run_task` update returns 0 rows, `_run_task` must early-exit before appending running/terminal events or writing output/error columns.
- Running compute cancel remains `none` unless PR0 finds an actual general-run cancel path; the background thread may continue after the facade-visible DB state is cancelled.
- General adapter KB allowlist is not automatic in V0. Unless PR0 finds a safe narrow helper, `runtime_options_json.kb_doc_ids` must be rejected for `adapter_kind='general_json_skill'`; otherwise it would look configured while the internal general runtime actually relies on facade-user role/department visibility.

## 9. Security

Required in V0:

- API key hashes only, never store raw key after creation;
- tenant filter on every external run/read query;
- exposure allowlist per tenant;
- production/sandbox mode checked against `external_api_keys.allowed_modes_json`;
- max request body and file size before staging; PR2 enforces a hard request-body cap and a safe default file-size cap when exposure policy omits `max_file_size_bytes`;
- PDF magic-byte sniffing for PDF adapter;
- PII-safe logs: no raw PDF text, no patient context in normal logs;
- no external caller-supplied internal IDs except the public `external_skill_id`.

KB scope:

- external exposures may specify `runtime_options_json.kb_doc_ids`;
- these IDs are internal admin configuration, never client-supplied request fields;
- case review adapters must not run as broad admin just to see KB documents;
- facade users must exist in `users` with a non-admin role unless PR0 proves a safer equivalent;
- PR0 must specify the minimum working facade user seed: username pattern, disabled-login/password strategy, role, and department policy;
- PR0 must prove whether current user/department visibility can enforce this scope, or whether a narrow helper must inject the allowlist safely;
- if the existing review entrypoint overwrites caller-provided KB scope, V0 must use a narrow helper rather than pretending `runtime_options_json.kb_doc_ids` is effective.

Admin-only in V0:

- create tenant;
- mint/revoke API key;
- create/disable exposure.

CLI or seed script is acceptable for V0; full admin UI can wait.

## 10. Observability

V0 minimum:

- structured log on create, claim, internal submit, terminal sync, cancel request;
- counters:
  - `external_run_create_total`
  - `external_run_terminal_total{adapter_kind,status}`
  - `external_worker_claim_total`
  - `external_worker_error_total`
  - `external_artifact_cleanup_total`
- admin SQL/debug endpoint can inspect one run by `external_run_id`.

No tenant-facing usage API in V0.

No tenant-facing events endpoint in V0. Clients poll `GET /skill-runs/{external_run_id}` until a terminal status. Admin inspect may show internal review/general events, but those are not part of the V0 external API contract.

## 11. Cleanup

File cleanup has two paths:

- request handler best-effort deletes staged files when validation/main transaction fails;
- janitor scans `${EXTERNAL_ARTIFACT_ROOT}/runs/` for non-`.part` files older than 24 hours with no matching `external_run_artifacts.storage_key`;
- `.part` files are skipped by the 24-hour orphan sweep and cleaned by a separate configurable pass, default 6 hours, because they represent interrupted uploads or failed pre-commit staging.

V0 uploads are single POSTs with no resumable upload protocol. The `.part` janitor should not affect active requests under normal operation; if production observes slow uploads near the threshold, raise the threshold rather than adding resumable-upload complexity to V0.

Retention cleanup for successful runs is V1. V0 does not add a `delete_after` column to `external_run_artifacts`.

## 12. PR Breakdown

### PR0: Internal Bridge Spike

Deliver:

- `tasks/spike-external-skill-facade-internal-bridge-2026-05-09.md`;
- current-code proof for:
  - facade user model;
  - `skill_installs`, required `skill_market_listings`, and department/KB access behavior;
  - minimum facade user seed SQL/auth-disable strategy;
  - case PDF file bridge decision and admin/library file-list isolation for `source_channel='external_facade'`;
  - admin default-list isolation for facade-created `review_runs`, `general_runs`, and unified skill-run entries;
  - every current `production_skill_runs_view` / `skill_runs_view` consumer and the service-level facade-hide filter it uses;
  - final `submit_external_review(...)` signature and behavior-difference table versus `create_review_queued(...)`;
  - `submit_external_review(...)` code-path overlap with `create_review_queued(...)`, including reused insert fields and deliberate divergences;
  - `submit_external_review(...)` helper error classification and public error-code mapping;
  - direct entrypoint reuse vs narrow helper for `general_json_skill`;
  - the same-transaction reverse-link strategy for `general_json_skill`: extend `create_general_task`, introduce `submit_external_general_task(...)`, or provide an equally indexed §5.7 replacement;
  - whether `general_json_skill` can honor `kb_doc_ids`, and if not, the adapter-specific validation that rejects that config;
  - if the `general_json_skill` queued-cancel CAS path is selected, the paired `_run_task` `AND status = 'queued'` guard required to prevent executor overwrite;
  - if the queued-cancel CAS path is selected, the `_run_task` early-exit behavior when the guarded update affects 0 rows;
  - per-adapter stale thresholds and adapter-specific timeout values;
  - internal status mapping viability;
  - how `external_run_id` is stored in internal metadata or nullable indexed internal columns;
  - forward/reverse internal-run reference conflict handling;
- explicit go/no-go checklist for PR1 schema freeze.

No production code is required, but lightweight scripts or local probes are allowed.

### PR1: Thin Schema + Admin Seed

Deliver:

- tables in §5, updated with PR0 decisions;
- `external_skill_runs.facade_user_id`;
- internal compatibility columns in §5.7 if PR0 selects them;
- default filtering for `files.source_channel='external_facade'` in library/admin file list paths if the copy/import bridge is selected;
- default filtering for facade-created internal `review_runs`, `general_runs`, and unified skill-run list entries;
- API key hashing helpers;
- seed/CLI helpers:
  - create tenant;
  - create or bind facade user;
  - check or seed skill market listing + skill install rows required by exposed skills;
  - mint key;
  - create exposure, draft by default; active only for adapter kinds shipped in current code;
  - disable exposure;
- unit tests for idempotency unique constraint, tenant isolation, exposure ID format, forbidden `_` runtime option keys, default hiding of external facade files from normal library listing, default hiding of facade-created internal runs from normal admin lists, and the `production_skill_runs_view` / `skill_runs_view` consumer-roster regression.

No worker, no adapter runtime yet.

### PR2: External API + Artifact Storage

Deliver:

- `GET /api/v1/external/skills`;
- `POST /api/v1/external/skill-runs`;
- `GET /api/v1/external/skill-runs/{id}`;
- `POST /api/v1/external/skill-runs/{id}/cancel`;
- local artifact write path with server-generated filenames;
- key-only idempotency replay;
- tests for auth, mode enforcement, duplicate key replay, cross-skill key mismatch, UUID route validation, path traversal rejection, and accepted-cancel writing `completed_at = NOW()` with the value visible to subsequent GET.

At this point runs can be created and remain `accepted`.

### PR3: Worker + Adapter Protocol + `general_json_skill`

Deliver:

- `python -m app.external.worker`;
- DB claim loop;
- adapter registry with service-layer allowlist;
- `general_json_skill` adapter;
- status sync from `general_runs`;
- stale-running janitor and startup hook;
- startup reconcile for forward/reverse internal-run reference drift;
- unknown adapter kind fails fast with `UNKNOWN_ADAPTER_KIND`;
- tests for claim, terminal projection, stale running failure, accepted cancel writing `completed_at`, terminal cancel no-op response shape, crash-after-submit reconcile, forward/reverse reference conflict handling, `general_json_skill` queued-vs-running cancel behavior, queued-cancel executor early-exit when the guarded update affects 0 rows, and `general_json_skill` running cancel guarantee split into DB state vs compute.

This PR proves the HTTP facade works end-to-end for JSON skills.

### PR4: `case_review_pdf` Adapter

Deliver:

- PDF request validation;
- required `submit_external_review(...)` narrow helper;
- helper bridge imports external artifact into an internal private `files` row owned by the facade user unless PR0 selected a no-`files` artifact path;
- bridge external artifact to internal review runtime without exposing internal file IDs;
- same-transaction write of `review_runs.external_run_id`;
- KB allowlist injection through `_accessible_kb_doc_ids`;
- internal run ref tracking;
- result projection;
- evidence invariant preserved;
- tests with mock review runtime and one integration-style happy path.

This PR proves the facade can expose the core clinical workflow.

### PR5: Hardening Before First External User

Deliver:

- basic admin inspect endpoint or SQL playbook;
- preferred admin inspect API path is `/api/v1/admin/external/skill-runs`, not an opt-in query flag on normal internal lists;
- orphan artifact janitor;
- admin repair command for manually retrying or failing external runs;
- deployment doc for shared artifact root, with separate process lists for the copy/import bridge and the narrow-helper bridge;
- smoke test against a sandbox key.

No conformance harness, no usage billing, no queue outbox.

## 13. Acceptance Criteria

V0 is done when:

- an external client can create and poll a `general_json_skill` run;
- an external client can create and poll a `case_review_pdf` run;
- both use the same external API envelope;
- external clients never see internal run IDs;
- same idempotency key replays the same external run;
- same idempotency key across different skills returns `409 CONFLICT_SKILL_MISMATCH`;
- accepted run can be cancelled before worker claim;
- running cancel guarantee is adapter-specific and honest: `general_json_skill` exposes DB-state best-effort and compute `none`; `case_review_pdf` may expose best-effort review cancellation;
- local artifacts never use `client_file_id` in the path;
- deployment doc states the shared artifact root requirement for the selected file bridge.

## 14. What Moves To V1

Move these back only after V0 has real external usage:

- enqueue outbox and Redis/arq publish recovery;
- stronger cancellation and cooperative cancel conformance;
- conformance harness;
- usage ledger and resource accounting;
- quota, per-key rate limiting, and per-tenant concurrency caps;
- billing/refund/settlement;
- webhooks;
- tenant-facing admin portal;
- S3/OSS artifact storage;
- multi-adapter marketplace or plugin SDK.

## 15. Implementation North Star

The useful V0 is boring:

```text
API key
  -> exposure lookup
  -> external run row
  -> DB worker
  -> adapter
  -> internal runtime
  -> projected result
```

Do not build a platform kernel before the first external caller proves the facade is worth hardening.
