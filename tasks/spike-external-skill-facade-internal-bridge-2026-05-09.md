# External Skill Facade PR0 Internal Bridge Spike

Date: 2026-05-09

Status: PR0 spike result draft. No production code changes in this spike.

Parent plan: `tasks/external-skill-facade-v0-plan-2026-05-08.md`.

## 0. Purpose

This spike answers the PR0 questions required before freezing PR1 schema for the External Skill Facade V0.

Scope:

- prove how the facade can safely call the existing case-review and general-skill runtimes;
- identify the minimal internal compatibility columns PR1 must add;
- define the helper signatures and code-path changes PR3/PR4 must implement;
- classify privacy-sensitive internal list surfaces that must hide facade-created rows by default.

Non-scope:

- no enqueue outbox;
- no multi-worker lease protocol;
- no usage ledger, quota, billing, webhook, or conformance harness;
- no production code implementation in this PR0 document.

## 1. Summary Decision

PR1 can freeze schema after accepting the decisions in this document and running the DB-data probes in §16.

V0 should use:

- one synthetic facade user per external tenant;
- local external artifacts staged under `EXTERNAL_ARTIFACT_ROOT`;
- copy/import into the existing `files` table for `case_review_pdf`, with `source_channel='external_facade'`;
- a required `submit_external_review(...)` helper for `case_review_pdf`;
- direct `create_general_task(...)` reuse for `general_json_skill` only after adding an optional `external_run_id` insert path;
- nullable indexed `review_runs.external_run_id` and `general_runs.external_run_id` reverse links;
- service/query-level default hiding for facade-created internal files/runs instead of rebuilding `skill_runs_view`;
- a single facade worker with DB polling and opportunistic sync, as described in the parent plan.

## 2. Facade User Model

### Decision

Use one synthetic facade user per external tenant.

Recommended shape:

- `user_id`: `external_facade:{tenant_id}` or a UUID stored on the tenant row;
- `username`: `external_facade_{tenant_slug_or_id}`;
- `role`: `member`;
- `access_profile`: `standard`;
- `department`: explicit PR0/tenant seed decision, never implicit admin;
- `is_active`: `false` if current internal service paths work with inactive lookup rows; otherwise `true` with an unguessable password and no public credential handoff.

PR1 seed code must not rely on a missing user row. Missing facade users are unsafe for review because the review path still has default-admin branches.

### Code Evidence

- `users` requires `username`, `password_hash`, `role`, and `is_active`: `backend/app/core/database_pg.py:1651-1666`.
- login rejects inactive users before password verification: `backend/app/services/auth_service.py:126-135`.
- `get_user_by_id(...)` still returns inactive rows and includes role/department: `backend/app/services/auth_service.py:101-109`.
- `create_review_queued(...)` defaults `_user_role = "admin"` before lookup and only changes it if the user row exists: `backend/app/services/review_service.py:2014-2020`.
- `_resolve_review_input(...)` has a similar default-admin branch before lookup: `backend/app/services/review_service.py:1822-1830`.
- `_resolve_review_approval_and_dept(...)` snapshots department only if the user row exists: `backend/app/services/review_service.py:1556-1564`.

### PR1 Schema/Seed Requirement

PR1 must include a seed/admin CLI path that creates or verifies facade users before any exposure can be activated.

Minimum seed output:

```sql
-- Template only. Exact user_id/tenant_id source is PR1 implementation detail.
INSERT INTO users(
  user_id, username, display_name, email, password_hash,
  role, access_profile, department, is_active, created_at, updated_at
) VALUES (
  :facade_user_id,
  :username,
  :display_name,
  NULL,
  :disabled_or_random_password_hash,
  'member',
  'standard',
  :department,
  :is_active,
  :now,
  :now
)
ON CONFLICT (user_id) DO UPDATE
SET role = 'member',
    access_profile = 'standard',
    department = EXCLUDED.department,
    updated_at = EXCLUDED.updated_at;
```

PR0 follow-up probe: verify whether `is_active=false` facade users are accepted by the internal review/general service paths. If yes, prefer inactive users because `authenticate_user(...)` rejects them. If not, use active users with a random unavailable password and keep auth/API credentials separate from internal facade user credentials.

## 3. Skill Install Gates

### Decision

PR1 admin seed must verify the internal skills exposed through V0 satisfy existing install gates. Do not bypass install checks by making the facade user admin.

For `general_json_skill`, the current runtime requires an active install row for `user_id IN ('system', 'default', facade_user_id)` unless the skill qualifies for `_system_skill_no_install(...)`.

### Code Evidence

- `skill_installs.listing_id` is `NOT NULL` and references `skill_market_listings`: `backend/app/core/database_pg.py:1558-1572`.
- `create_general_task(...)` Gate 4 checks active installs for `('system', 'default', user_id)` and raises `ValueError("skill not installed")` if the check fails: `backend/app/services/general_task_service.py:500-509`.

### PR1 Requirement

PR1 seed must not blindly insert `skill_installs`; it must first ensure a compatible `skill_market_listings` row exists when a new install row is needed.

PR0/PR1 DB probe:

```sql
SELECT installed_skill_id, user_id, status, listing_id, installed_version_id, pin_version
FROM skill_installs
WHERE installed_skill_id = ANY(:v0_internal_skill_ids)
  AND user_id IN ('system', 'default', :facade_user_id)
  AND status = 'active';
```

If this returns no usable install for a `general_json_skill` exposure, PR1 must either seed the listing/install pair or reject the exposure.

## 4. Case PDF Artifact Bridge

### Decision

Use copy/import into `files` for V0, with `files.source_channel='external_facade'`, owned by the facade user.

Reason: the existing review case path links case files through `review_case_files.file_id`, and `_load_files(...)` rejects file IDs that are not in `files`.

Do not store external PDFs only in `external_run_artifacts` and pass local paths directly to the existing review runtime in V0. That would require deeper review runtime surgery and a wider deployment/shared-volume contract.

### Code Evidence

- `files` has `source_channel`, `owner_user_id`, `visibility_scope`, and storage fields that can represent the imported copy: `backend/app/core/database_pg.py:222-245`.
- `_load_files(...)` performs `SELECT * FROM files WHERE file_id = %s` and raises when missing: `backend/app/services/review_service.py:1463-1470`.
- `_ensure_review_case(...)` inserts `review_case_files(case_id, file_id, ...)`: `backend/app/services/review_service.py:1656-1707`.
- `create_review_queued(...)` calls `_load_files(...)` before inserting the review run: `backend/app/services/review_service.py:1999-2002`.

### Import Row Requirements

The imported file row should use:

- `source_channel='external_facade'`;
- `visibility_scope='user'`;
- `owner_user_id=facade_user_id`;
- `uploaded_by=facade_user_id`;
- `storage_backend='local'`;
- `storage_key` or `stored_path` pointing to the committed external artifact copy;
- `file_sha256` and `file_size_bytes` copied from the external artifact validation result.

PR1 does not need a `review_case_files.external_artifact_id` column if V0 uses the `files` copy/import bridge.

### Current `files` Consumer Roster

PR1 must classify current `files` consumers before patching only the main library list. Initial roster:

| Consumer | Intent | Default facade behavior |
| --- | --- | --- |
| `backend/app/services/library_file_service.py:69` / `backend/app/api/v1/library.py:695` | default file/library list | exclude `source_channel='external_facade'` |
| `backend/app/api/v1/library.py:861` | explicit file get-by-id | include only after existing object access check or explicit external-facade admin inspect |
| `backend/app/api/v1/library.py:876` / `backend/app/api/v1/library.py:900` | download / text preview by file ID | include only after existing object access check or explicit external-facade admin inspect |
| `backend/app/services/storage_integrity_service.py:150`, `:164`, `:689` | admin storage health scans | exclude from normal health reports unless external-facade storage audit is explicitly requested |
| `backend/app/services/file_binding_service.py:43`, `:94`, `:181` | skill/file binding lists | exclude; facade PDFs must not become bindable KB or skill files |
| `backend/app/services/upload_service.py:319`, `:620`, `:788` | upload dedup / lookup | exclude from normal dedup candidates unless the request is the same external facade import flow |
| `backend/app/services/session_artifact_service.py:498` | session attachment/content resolution | include only by explicit reference after caller access check; not listable |
| `backend/app/services/general_task_service.py:759`, `:2634`, `:3741` | runtime file resolution / inline context | reject external-facade files for normal general runtime unless a future adapter explicitly allows them |
| `backend/app/services/review_service.py:1466`, `:2223` | review case file loading / report detail | include only for the internal review run that owns the facade file |
| `backend/app/services/general_agent_runtime_service.py:440` | bound KB file resolution | exclude unless the backing KB doc is explicitly public/allowed; external facade PDFs are not KB bindings |
| `backend/app/api/v1/skill_studio.py:1187` | Skill Studio file search/list | exclude |
| `backend/app/api/v1/kb.py:295` / `backend/app/services/kb_service.py:*` | KB source-file lookup | exclude from normal KB browsing; include only if the file is deliberately promoted into KB, which V0 does not do |

The PR1 regression should not only test `list_library_files(...)`; it should keep this roster current for any `FROM files` / `JOIN files` consumer that can list or expose file metadata to an admin or user.

## 5. KB Scope For `case_review_pdf`

### Decision

`case_review_pdf` must use a required narrow helper, `submit_external_review(...)`. Direct `create_review_queued(...)` is not acceptable for V0.

The helper must compute the exact allowed KB doc set as:

```text
allowed_doc_ids = intersection(exposure.kb_doc_ids, resolve_readable_doc_ids(facade_user, is_admin=False))
```

Then it must inject `runtime_options["_accessible_kb_doc_ids"] = allowed_doc_ids` inside the same internal flow that inserts the review run.

If `exposure.kb_doc_ids` is empty or omitted for `case_review_pdf`, V0 should reject activation or run creation rather than silently giving the facade user all readable KB docs.

### Code Evidence

- `create_review_queued(...)` overwrites `_accessible_kb_doc_ids` unconditionally by calling `resolve_readable_doc_ids(...)`: `backend/app/services/review_service.py:2011-2026`.
- Retrieval nodes consume `_accessible_kb_doc_ids`, not public `kb_doc_ids` config. The parent plan already captured this, and current review service confirms the overwrite.
- `resolve_readable_doc_ids(...)` uses admin/all vs non-admin KB tier visibility: `backend/app/services/library_access_service.py:91-121`.
- KB tier visibility grants admins `TRUE`, while non-admin visibility is limited to system, same department, personal owner, and legacy visibility rules: `backend/app/services/library_access_service.py:62-88`.

### Helper Signature

Final PR0 helper contract:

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

Return shape:

```python
{
    "kind": "review_run",
    "run_id": review_run_id,
    "case_id": case_id,
}
```

### Behavior Difference Versus `create_review_queued(...)`

| Area | `create_review_queued(...)` today | `submit_external_review(...)` requirement |
| --- | --- | --- |
| User lookup | Missing user can fall through admin defaults in parts of the path | facade user must exist and be non-admin |
| File handling | requires internal `files.file_id` | receives already imported external facade file ID |
| KB scope | overwrites `_accessible_kb_doc_ids` from user visibility | injects intersection of exposure allowlist and facade-user readable docs |
| Review types | accepts payload review types or selected skills | selected_skill_ids are source of truth; derive review types |
| Reverse link | no `review_runs.external_run_id` | write `review_runs.external_run_id` in same insert transaction |
| Error model | raw internal exceptions | map to public facade error codes |

### Code-Path Overlap

PR4 may reuse these existing pieces from `review_service.py`:

- `_assert_selected_skills(...)` / selected-skill validation;
- `_resolve_selected_skill_snapshots(...)`;
- `_apply_engine_routing(...)`;
- `_assert_kb_bindings_ready(...)`, after the helper computes allowed KB docs;
- `_ensure_review_case(...)`, provided the imported file ID is in `files`;
- terminal/progress event append helpers;
- `_enqueue_review_workflow_job(...)` if the helper preserves the current internal review queue handoff.

PR4 must deliberately diverge from `create_review_queued(...)` in:

- KB scope injection;
- facade user missing-row handling;
- `review_runs.external_run_id` insert column;
- public error mapping;
- avoiding external request control over internal underscore runtime options.

## 6. `submit_external_review(...)` Error Classification

Use one public error code for submit failures unless the failure maps to an existing public auth/exposure error before helper entry.

| Helper failure class | Example trigger | Public external error |
| --- | --- | --- |
| `facade_user_invalid` | facade user missing or role is admin | `INTERNAL_SUBMIT_FAILED` |
| `artifact_missing` | imported file row missing or artifact not committed | `INTERNAL_SUBMIT_FAILED` |
| `kb_scope_violation` | requested KB doc not readable by facade user | `INTERNAL_SUBMIT_FAILED` |
| `kb_scope_empty` | intersection yields no docs | `INTERNAL_SUBMIT_FAILED` |
| `skill_version_unavailable` | selected skill has no published usable version | `INTERNAL_SUBMIT_FAILED` |
| `review_skill_mismatch` | selected skills derive no compatible review type | `INTERNAL_SUBMIT_FAILED` |
| `review_runtime_rejected` | KB binding or engine routing rejects | `INTERNAL_SUBMIT_FAILED` |
| `internal_unexpected` | uncaught internal exception | `INTERNAL_SUBMIT_FAILED` |

The external error JSON should keep a stable top-level code and put internal details only in admin-visible diagnostics.

## 7. `general_json_skill` Bridge

### Decision

Keep `general_json_skill` thin, but do not use a post-insert reverse-link update.

Recommended PR3 implementation path:

- extend `create_general_task(...)` with optional keyword `external_run_id: str | None = None`;
- include `general_runs.external_run_id` in the same `INSERT INTO general_runs` statement when provided;
- return the existing general run response shape;
- keep executor submission behavior unchanged except for the queued-cancel guard described below.

This is smaller than a full `submit_external_general_task(...)` helper and satisfies the same-transaction reverse-link rule.

### Code Evidence

- Current `create_general_task(...)` signature has no `external_run_id`: `backend/app/services/general_task_service.py:464`.
- Current general insert has no `external_run_id` column and commits before executor submission: `backend/app/services/general_task_service.py:636-681`.
- `general_runs` currently has no `external_run_id`: `backend/app/core/database_pg.py:1443-1495`.

### PR1/PR3 Requirement

PR1 adds `general_runs.external_run_id` as nullable, unique where non-null, indexed.

PR3 extends `create_general_task(...)` to write it in the insert transaction. Post-insert update remains forbidden.

If PR1 rejects the column, PR1 must provide an equally indexed reverse lookup. JSON text scans are not acceptable.

## 8. General Adapter KB Scope

### Decision

Reject `runtime_options_json.kb_doc_ids` for `adapter_kind='general_json_skill'` in V0.

Reason: the current general runtime accepts explicit KB/file scope through internal options and resolver paths, but PR0 has not proven a safe external allowlist injection path equivalent to `case_review_pdf`.

### Code Evidence

- `create_general_task(...)` extracts explicit KB scope from `payload.get("options")`: `backend/app/services/general_task_service.py:537-540`.
- Deep-agent bound file resolution passes selected doc/collection IDs through resolver calls: `backend/app/services/general_task_service.py:550-584`.
- The same function also has runtime, safe-mode, and bound-file gates that are not external-facade aware: `backend/app/services/general_task_service.py:542-600`.

### V0 Rule

If an exposure has `adapter_kind='general_json_skill'`, activation or admin seed validation must reject `kb_doc_ids` until a later PR proves a safe narrow helper.

This prevents a dangerous fake contract where admin config looks scoped but the runtime actually follows facade-user visibility.

## 9. General Cancel Behavior

### Decision

Choose queued-cancel CAS for `general_json_skill`, with the required `_run_task` paired guard and early exit.

External contract remains honest:

- `running_db_state`: best effort;
- `running_compute`: none.

### Required Internal Behavior

Cancel handler:

1. facade service writes `external_skill_runs.cancel_requested_at` first;
2. adapter writes `general_runs.cancel_requested_at = NOW()` if an internal run exists;
3. if internal status is `queued`, CAS to `cancelled`;
4. if internal status is `running`, use the guarded terminal pattern already used by chat cancel;
5. if adapter cancel raises, facade returns current run state and logs the exception.

Executor guard:

```sql
UPDATE general_runs
SET status = 'running', started_at = %s
WHERE run_id = %s
  AND status = 'queued'
RETURNING run_id;
```

If this returns no row, `_run_task` must exit before appending running/terminal events or writing output/error columns.

### Code Evidence

- Existing `_run_task(...)` currently changes status to running with no `status='queued'` guard: `backend/app/services/general_task_service.py:3384-3395`.
- `mark_run_terminal(...)` only updates rows currently in `running`: `backend/app/services/general_run_lifecycle_service.py:41-100`.
- Chat cancel already uses the DB-state cancel pattern: set `cancel_requested_at`, then call `mark_run_terminal(..., "cancelled")`: `backend/app/api/v1/chat.py:2716-2727`.

## 10. Internal Reverse Links And Reconcile

### Decision

PR1 adds:

- `review_runs.external_run_id VARCHAR NULL`;
- `general_runs.external_run_id VARCHAR NULL`.

Both get:

- partial unique index where non-null.

### Same-Transaction Rule

The internal reverse link must be inserted in the same transaction that creates the internal run row.

Not acceptable:

```sql
INSERT INTO general_runs(...);
UPDATE general_runs SET external_run_id = :external_run_id WHERE run_id = :run_id;
```

Reason: the facade worker can crash between the insert and update, creating an orphan that cannot be repaired without JSON scans or manual guessing.

### Startup Reconcile Cases

PR3 worker startup must handle:

1. `external_skill_runs.status='running'` and `internal_run_ref_json IS NULL`, but an internal run exists with matching `external_run_id`: backfill `internal_run_ref_json`.
2. `internal_run_ref_json` points to an internal run, but the internal run has no matching reverse `external_run_id`: mark `INCONSISTENT_INTERNAL_REF` and require admin repair.
3. internal reverse link exists for an external run that is already external-terminal or belongs to another external row: mark `INCONSISTENT_INTERNAL_REF`.

## 11. Admin/Internal Visibility Isolation

### Decision

Use service/query-level default hiding. Do not rebuild `skill_runs_view` or `production_skill_runs_view` for V0.

Admin access policies are intentionally broad and cannot be trusted to hide facade rows by default.

### Code Evidence

- `object_access_policy.build_object_read_where(...)` returns `TRUE` for admin: `backend/app/services/object_access_policy.py:54-55`.
- `list_library_files(...)` currently hides only `source_channel='sentinel'`, not `external_facade`: `backend/app/services/library_file_service.py:87-92`.
- `review_runs` and `general_runs` do not currently expose `external_run_id` columns for filtering: `backend/app/core/database_pg.py:620-656` and `backend/app/core/database_pg.py:1443-1495`.
- `skill_runs_view` and `production_skill_runs_view` do not project `external_run_id`: `backend/app/core/database_pg.py:3779-3843`.

### Required Default Hides

PR1 filters:

- default file/library listings exclude `files.source_channel='external_facade'`;
- default `list_reviews` excludes `review_runs.external_run_id IS NOT NULL`;
- default `list_general_tasks` excludes `general_runs.external_run_id IS NOT NULL`;
- default unified skill-run lists exclude `COALESCE(rr.external_run_id, gr.external_run_id) IS NOT NULL`.

Explicit facade inspect path:

- `/api/v1/admin/external/skill-runs`;
- can include facade rows by `external_run_id`, `tenant_id`, or `external_skill_id`;
- should not be a casual query flag on normal library/review/general list endpoints.

### Current `production_skill_runs_view` Consumer Roster

PR1 must add a regression test that greps for `production_skill_runs_view` / `skill_runs_view` and requires each consumer below to be classified. Initial classification:

| Consumer | Intent | Has `rr`/`gr` join today? | Default facade behavior / PR1 action |
| --- | --- | --- | --- |
| `backend/app/services/skill_run_router_service.py:866` | unified skill-run list | yes, both | exclude with `COALESCE(rr.external_run_id, gr.external_run_id) IS NULL` |
| `backend/app/services/skill_run_router_service.py:980` | route base lookup by run id | no | include only for explicit access-controlled get/detail paths; do not add default-list filter here |
| `backend/app/services/skill_run_router_service.py:1514` | skill-run detail by id | no in base lookup; detail later checks concrete table | include only through explicit access-controlled get/detail paths; normal admin facade inspect should use external admin route |
| `backend/app/services/skill_run_router_service.py:1595` | skill-run events by id | no in base lookup; events later check concrete table | include only through explicit access-controlled get/detail paths |
| `backend/app/services/general_task_service.py:1391` | general get-by-id detail | yes, `gr` | include for explicit by-id calls; facade admin inspect can use it after external access check |
| `backend/app/api/v1/chat.py:333` | session general-run progress | yes, `gr` | exclude unless tied to a normal chat session owner; facade runs should not be linked to chat sessions |
| `backend/app/api/v1/chat.py:483` | pinned-skill pending result repair | yes, `gr` | exclude facade runs |
| `backend/app/api/v1/chat.py:1672` | previous run artifact carry-over | yes, `gr` | exclude facade runs |
| `backend/app/api/v1/chat.py:2593` | session run history | yes, `gr` | exclude facade runs |
| `backend/app/services/session_artifact_service.py:633` | resolve run output as content ref | yes, `gr` | include only for explicit artifact/content refs after caller access check |
| `backend/app/services/run_artifact_service.py:97` | resolve run skill bundle root | no `gr` join | include only for explicit run artifact paths after caller access check; if PR1 chooses exclusion here, add a `general_runs gr` join first |
| `backend/app/services/audit_service.py:157` | general task audit list | yes, `gr` | exclude from normal internal audit list; facade inspect path gets separate audit |
| `backend/app/services/audit_service.py:185` | audit count query | yes, `gr` | same as audit list |
| `backend/app/services/scheduled_task_service.py:232` | scheduled task recent runs | yes, `gr` | exclude; facade runs are not scheduled-task runs |
| `backend/app/services/skill_lifecycle_service.py:50` | historical run count for archive/delete decision | no | exclude facade rows unless product decides external facade runs should block archive; add `review_runs rr` / `general_runs gr` joins before filtering |
| `backend/app/services/skill_normalizer/ops_scan.py:72` | NL evidence monitor | no | exclude facade rows from normal NL-authoring ops scan; add concrete run joins or document why facade rows are part of the monitor |
| `backend/app/core/database_pg.py:3874` | view definition `v_nl_authoring_evidence_link_monitor` | no | exclude facade rows or document why facade rows are part of NL evidence monitoring; this view definition needs explicit joins if excluding |

Definition/comment hits in `database_pg.py` that create/drop the views are not runtime consumers, but the grep regression should allowlist them separately.

## 12. Stale Thresholds

### Decision

Use facade-worker heartbeat staleness to detect facade worker loss, not internal runtime slowness.

Initial thresholds:

| Adapter | Facade worker stale threshold | Internal runtime timeout interpretation |
| --- | --- | --- |
| `case_review_pdf` | 2h without facade heartbeat | internal review status is source of truth if sync pass is alive |
| `general_json_skill` | 2h without facade heartbeat | internal general status is source of truth if sync pass is alive |

If sync pass continues to run, an internal run remaining queued/running is not `EXTERNAL_WORKER_LOST`; it is an internal runtime delay and should remain externally `running` until projected terminal or separate admin action.

PR3 should implement `janitor_cleanup_stale_external_runs(...)` with adapter-threshold inputs, not hardcode a single `max_age_hours=2` signature.

## 13. Storage And Cleanup

Decision inherited from parent plan:

- `EXTERNAL_ARTIFACT_ROOT` defaults to `${STORAGE_ROOT}/external`;
- artifact `storage_key` is relative to `EXTERNAL_ARTIFACT_ROOT`, e.g. `runs/{tenant_id}/{external_run_id}/{artifact_id}`;
- `.part` uploads are cleaned after 6h;
- orphan final-name files under `${EXTERNAL_ARTIFACT_ROOT}/runs/` with no DB row are cleaned after 24h;
- successful-run retention cleanup is V1 and V0 does not add `delete_after`.

Code evidence:

- `STORAGE_ROOT` exists in settings: `backend/app/core/config.py:335-347`.

## 14. Public Status Mapping

### `case_review_pdf`

| Internal review status | External status | Error code |
| --- | --- | --- |
| `enqueueing`, `queued`, `running` | `running` | null |
| `success` | `succeeded` | null |
| `cancelled` | `cancelled` | null |
| `blocked` | `failed` | `BLOCKED_NO_EVIDENCE` |
| `partial_failed` | `failed` | `PARTIAL_FAILED` |
| `failed` | `failed` | internal mapped code |

### `general_json_skill`

| Internal general status | External status | Error code |
| --- | --- | --- |
| `queued`, `running` | `running` | null |
| `success` | `succeeded` | null |
| `cancelled` | `cancelled` | null |
| `failed` | `failed` | internal mapped code |

`GET /external/skill-runs/{external_run_id}` reads only the facade row after worker sync projection. GET is not the primary sync engine.

## 15. PR1 Schema Freeze Checklist

PR1 may start after reviewers accept these schema-impacting decisions:

- `external_skill_runs` has `facade_user_id`, `internal_run_ref_json`, status/timestamps, idempotency linkage, and error/result JSON as described in parent plan.
- `external_run_artifacts` stores external artifact metadata; active storage keys are relative to `EXTERNAL_ARTIFACT_ROOT`.
- `review_runs.external_run_id` nullable indexed reverse link is added.
- `general_runs.external_run_id` nullable indexed reverse link is added.
- No `review_case_files.external_artifact_id` column in V0 because V0 uses copy/import into `files`.
- No `external_provider_calls`, usage ledger, outbox, conformance table, or custom usage-unit registry.
- No `delete_after` column in V0.
- `files.source_channel='external_facade'` is used as a string value; no enum migration is needed unless PR1 discovers a hidden DB constraint.

## 16. PR0 Data Probes Before PR1

These are DB-data checks, not code-shape checks. They should be run in the target dev/staging DB before PR1 schema freeze:

### Facade User Probe

```sql
SELECT user_id, username, role, access_profile, department, is_active
FROM users
WHERE user_id = :facade_user_id;
```

Expected:

- row exists;
- role is not `admin`;
- department decision is explicit;
- login-disabled strategy documented.

Integration probe:

- create or select a non-admin facade user with the intended `is_active` value;
- call the planned internal bridge path in dry-run/mock form with that `facade_user_id`;
- verify `get_user_by_id(...)` returns the row, review/general service code does not reject inactive service users, and KB resolution runs with `is_admin=false`;
- if inactive users fail any internal path, PR1 must seed active-but-non-login facade users with random unavailable passwords and keep external API credentials separate.

### General Skill Install Probe

```sql
SELECT installed_skill_id, user_id, status, listing_id, installed_version_id, pin_version
FROM skill_installs
WHERE installed_skill_id = ANY(:general_skill_ids)
  AND user_id IN ('system', 'default', :facade_user_id)
  AND status = 'active';
```

Expected:

- every V0 `general_json_skill` exposure has a usable install or is rejected before activation.

### Case Review KB Probe

```sql
SELECT d.doc_id, d.kb_tier, d.visibility_scope, d.owner_user_id, d.department_id, d.is_searchable
FROM kb_documents d
WHERE d.doc_id = ANY(:case_review_exposure_kb_doc_ids);
```

Expected:

- each doc is active/searchable through its backing file;
- each doc is readable by the facade user under `resolve_readable_doc_ids(..., is_admin=false)`;
- the intersection is non-empty.

### View Consumer Probe

```bash
rg -n "production_skill_runs_view|skill_runs_view" backend/app
```

Expected:

- every runtime consumer is represented in §11's roster;
- new consumers fail the PR1 grep-regression test until classified.

## 17. PR Implementation Split

### PR1

- Add external facade schema tables from parent plan.
- Add `review_runs.external_run_id`.
- Add `general_runs.external_run_id`.
- Add facade user/admin seed validation.
- Add default hide filters for files/reviews/general/unified list surfaces.
- Add consumer-roster grep regression.
- No worker or adapter runtime.

### PR2

- API key auth, exposure lookup, POST/GET/cancel endpoints.
- Key-only idempotency.
- Accepted-cancel writes `completed_at`.
- Cancel endpoint swallows adapter cancel exceptions and returns current state.

### PR3

- Single facade worker.
- `general_json_skill` adapter.
- Extend `create_general_task(...)` with same-transaction `external_run_id`.
- Queued-cancel CAS plus `_run_task` guarded start and 0-row early exit.
- Startup reconcile for forward/reverse references.

### PR4

- `case_review_pdf` adapter.
- `submit_external_review(...)` helper.
- External artifact import into `files`.
- KB allowlist intersection.
- Same-transaction `review_runs.external_run_id`.

### PR5

- Dedicated admin external inspect path.
- Janitors and operator repair commands.
- Deployment note for `EXTERNAL_ARTIFACT_ROOT`.

## 18. Go/No-Go

### PR0 To PR1 Go

Go when:

- facade user seed strategy is accepted;
- `case_review_pdf` helper contract is accepted;
- `general_json_skill` reverse-link strategy is accepted;
- default hide filters and consumer roster are accepted;
- DB probes in §16 pass or the failing exposures are removed from V0 seed;
- PR1 schema checklist in §15 is unchanged by new findings.

### PR1 No-Go

Do not start PR1 if any of these remain true:

- facade user may be missing or admin;
- `case_review_pdf` can call direct `create_review_queued(...)`;
- `general_json_skill` relies on post-insert `external_run_id` update;
- default admin lists can show facade-created files/runs;
- `kb_doc_ids` appears configurable for an adapter that cannot enforce it;
- PR1 needs any outbox, usage ledger, provider-call table, or conformance harness to feel safe.
