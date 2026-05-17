# External Skill API Generalization Profile Plan

Date: 2026-05-16

Repo/worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-skill-external-api`

Status: revised next-stage plan for Claude review after first review pass

## 0. Why This Plan Exists

The completed External Skill Facade work gives us the first safe V0:

- version-pinned external exposure metadata in `skill_version_external_interfaces`;
- readiness resolver;
- `general_file_skill` for general task + PDF uploads;
- admin create/list/detail/update/rotate/validate APIs;
- minimal Skill Detail `External API` tab;
- smoke/docs for the insurance appeal pilot.

That V0 was intentionally narrow. It proved the boundary and file-handling model, but it did not yet make every eligible skill automatically exposable.

The next stage is not to hand-open one skill at a time. The next stage is to introduce a certified external interface profile layer, then materialize concrete per-version external interface rows from those profiles. That lets us safely say:

- all skill versions that match a certified profile can be made externally callable;
- skill families without a certified profile remain explicitly unsupported or blocked;
- admins do not choose raw `adapter_kind`;
- runtime code still does not read external metadata.

The immediate driving case is:

- skill: `病历质控0514`
- `skill_id`: `6be6d766-3256-4128-9749-39808aaddf08`
- known current published `skill_version_id`: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- `capability_type`: `chart_qc`
- `execution_profile`: `medical_strict`
- `runtime_adapter`: `clinical_case`
- current readiness problem: no `skill_version_external_interfaces` row, so resolver returns `EXTERNAL_INPUT_CONTRACT_MISSING`.

This skill should become exposable as part of a generic `chart_qc + clinical_case + medical_strict` profile, not as a one-off special case.

## 1. Goals

1. Make external API exposure profile-driven, so eligible skill families can be exposed without writing per-skill custom adapter code.
2. Make `病历质控0514` externally callable through the generic chart QC clinical-case profile.
3. Enable all existing and future eligible `chart_qc` published versions to get external interface metadata automatically or through an idempotent backfill.
4. Add the missing case-review setup path: tenant facade user, selected skill version pin, and KB allowlist.
5. Add a real management surface that shows all skills or skill versions with one of these states:
   - ready to expose;
   - blocked by setup;
   - unsupported because no certified profile or adapter exists.
6. Keep the current external facade invariants intact.

## 2. Non-Goals

These are still out of scope for this plan:

- marketplace;
- billing;
- webhook delivery;
- tenant portal;
- per-tenant quota system;
- outbox;
- public adapter SDK;
- arbitrary admin-authored adapter code;
- exposing every skill by ignoring profile safety checks;
- making runtime paths read external interface metadata.

A small profile conformance check is in scope by PR 5, because broadening to many skill families needs a minimal regression guard. This is not the large formal conformance harness that V0 intentionally avoided.

## 3. Hard Invariants From V0.4

These must remain true throughout all five PRs:

1. Do not write external interface metadata into `skill_versions.launch_contract_json`.
2. Do not create metadata-only skill versions.
3. Continue using `skill_version_external_interfaces` as the per-version boundary metadata table.
4. External interface/profile metadata may only be read by:
   - readiness resolver;
   - exposure validators;
   - external adapters;
   - admin UI/API;
   - publish/backfill materialization jobs.
5. Runtime paths must not read external interface/profile metadata:
   - `create_general_task`;
   - `_run_task`;
   - chat tools;
   - LangGraph runtime nodes;
   - chart QC runtime execution;
   - review runtime internals except the external adapter handoff surface.
6. Admin UI must not expose raw `adapter_kind` selection.
7. External callers must never provide internal runtime fields such as:
   - `runtime_origin`;
   - `selected_skill_ids`;
   - `kb_doc_ids`;
   - `runtime_options.selected_skill_ids`;
   - `runtime_options.kb_doc_ids`;
   - `launch_contract_overrides`;
   - internal file IDs;
   - storage keys.
8. External results must not expose internal IDs:
   - `general_run_id`;
   - `review_run_id`;
   - `file_id`;
   - `storage_key`;
   - internal error text.
9. Existing internal file resolvers must continue excluding or failing closed on `source_channel='external_facade'`.
   - General path: `general_task_service._resolve_runtime_files_with_warnings` must continue excluding external facade files.
   - External general path must continue using a separate external facade file resolver.
   - Review path is trickier because `case_review_pdf` currently hands one controlled external artifact into `review_service.submit_external_review`. PR H must explicitly document and test this boundary: regular internal review creation must not be able to select arbitrary `source_channel='external_facade'` files, while the external adapter may pass exactly the imported artifact file after matching `external_run_id`, `runtime_origin`, owner, and exposure.
10. External facade file resolution must remain a separate resolver, not a boolean flag on the internal resolver.

## 4. Target Architecture

### 4.1 Terms

`External interface row`

The concrete per-version row in `skill_version_external_interfaces`. This is the source of truth that an exact skill version has an external input/output contract.

`External interface profile`

A developer-certified template that says a family of skill versions can be represented as a public API shape. It is not runtime metadata. It is used to generate or validate concrete external interface rows.

`External adapter`

The backend execution adapter that maps a public external request to an existing internal runtime path, for example `general_file_skill` or `case_review_pdf`.

### 4.2 Profile Matching Axes

Profiles should match on explicit, auditable fields. Initial axes:

- `capability_type`;
- `runtime_adapter`;
- `execution_profile`;
- `runtime_mode` when relevant;
- published version state;
- optional `domain_engine` or authoring metadata only if needed.

Initial profiles:

| profile_id | Match | External Shape | Adapter | Status |
| --- | --- | --- | --- | --- |
| `general_task.text_json.v1` | general flexible/deep-agent text-only skill | Text JSON API | `general_json_skill` | existing |
| `general_task.file_pdf.v1` | general flexible/deep-agent with PDF upload contract | File Task API | `general_file_skill` | existing |
| `chart_qc.clinical_case.single_pdf.v1` | `capability_type=chart_qc`, `runtime_adapter=clinical_case`, `execution_profile=medical_strict` | Single PDF Case Review API | `case_review_pdf` | to complete |
| future profiles | medication analysis, table batch, directory query | TBD | TBD | blocked until certified |

### 4.3 Resolver Behavior

The resolver should keep concrete rows authoritative:

1. If `skill_version_external_interfaces` has a row, validate and derive readiness from that row.
2. If no row exists but a certified profile matches, return a profile recommendation and a materialization candidate.
3. Exposure creation should not silently invent a contract unless that is explicitly part of a materialization flow. The safer default is: materialize the row first, then create the exposure.
4. If no row and no profile match, return `EXTERNAL_INPUT_CONTRACT_MISSING` or a clearer `EXTERNAL_PROFILE_UNSUPPORTED`, depending on final API compatibility.

### 4.4 Exposure Flow After This Plan

```mermaid
flowchart TD
  A["Published skill version"] --> B["Profile matcher"]
  B -->|"matched"| C["Materialize skill_version_external_interfaces row"]
  B -->|"no match"| U["Unsupported in admin UI"]
  C --> D["Readiness resolver"]
  D -->|"ready"| E["Create exposure"]
  D -->|"blocked by setup"| S["Admin configures tenant / KB allowlist / file policy"]
  S --> D
  E --> F["External caller uses POST /api/v1/external/skill-runs"]
```

## 5. PR Breakdown

Implement this as five reviewable PRs. Use stacked branches if convenient, but each PR must remain independently reviewable.

Recommended names:

- PR F: External Interface Profile Registry
- PR G: Chart QC Clinical Case Profile + Backfill
- PR H: Case Review Setup Path + Chart QC External Smoke
- PR I: Publish-Time Auto Materialization + Drift Reports
- PR J: External APIs Management Page + Broader Profile Rollout

## 6. PR F: External Interface Profile Registry

### Goal

Introduce a profile registry that can decide whether a published skill version has a certified external API shape.

This PR should not expose new skills by itself. It should add the vocabulary and tests needed for the next PRs.

### Expected Code Shape

Add a new service, for example:

- `backend/app/services/external_interface_profile_service.py`

Likely model:

```python
class ExternalInterfaceProfile(BaseModel):
    profile_id: str
    label: str
    match: ExternalInterfaceProfileMatch
    adapter_kind: str
    interface_template: ExternalInterfaceV1
    setup_requirements: list[str] = []
```

The exact implementation can be simpler, but it must have:

- stable `profile_id`;
- deterministic match function;
- deterministic interface generation;
- no DB writes from resolver-only paths.

### Required Profiles In PR F

Define profiles, but only enable materialization in later PRs:

1. `general_task.text_json.v1`
2. `general_task.file_pdf.v1`
3. `chart_qc.clinical_case.single_pdf.v1`

For future profiles, include them only as comments or docs, not as enabled code, unless their adapter and safety checks exist.

Future profile placeholders should live in one obvious place, for example `_FUTURE_PROFILES_NOT_YET_ENABLED = [...]` inside `external_interface_profile_service.py`, so reviewers can grep the future backlog without accidentally enabling it. Suggested entry shape:

```python
{"profile_id": "medication_analysis.clinical_case.single_pdf.v1", "todo": "DB audit + projection review", "blocking_pr": None}
```

### Profile Evolution Policy

Profile IDs are versioned on purpose. Any schema-visible contract change must create a new profile ID, for example `.v1` to `.v2`. Tiny typo fixes in labels/comments may stay in-place, but changes to accepted fields, file policy, result shape, setup requirements, or adapter mapping must bump the profile version.

When a `.v2` profile appears, existing `.v1` materialized rows are not migrated automatically. The drift report should mark them as "older profile version"; an admin/reviewer then decides whether to keep or replace them through the drift response flow in PR I.

### Resolver Changes And UI State

`backend/app/services/external_skill_exposure_readiness_service.py` should:

- continue loading the concrete `skill_version_external_interfaces` row;
- if missing, ask the profile registry whether there is a candidate profile;
- return enough information for admin UI to say "profile exists, metadata not materialized yet";
- not let frontend replicate profile matching logic.

Suggested response additions:

```json
{
  "profile": {
    "profile_id": "chart_qc.clinical_case.single_pdf.v1",
    "label": "Single PDF Chart QC API",
    "materialization_status": "missing"
  }
}
```

Use `profile.materialization_status`, not `materialization_required`, to avoid confusion with `interface.implemented`. Allowed values are `missing`, `present`, and `drift`.

Allowed combinations:

| Case | `status` | `interface` | `profile.materialization_status` | UI badge | Create exposure |
| --- | --- | --- | --- | --- | --- |
| Row exists, adapter/setup ready | `ready` | present | `present` | Ready | enabled |
| Row exists, adapter missing | `blocked` | present | `present` | Blocked: adapter missing | disabled |
| No row, profile matches | `blocked` with `EXTERNAL_PROFILE_NOT_MATERIALIZED` | absent or candidate-only | `missing` | Needs materialization | disabled |
| Row exists, `case_review_pdf` setup missing | `blocked` | present | `present` | Needs setup | disabled until PR H; after PR H, enabled only when setup fields are valid |
| No row and no profile | `unsupported` | null | null | Unsupported | disabled |

For PR F, materialization is CLI/backfill-only. The Skill Detail UI may show "Needs materialization" with the profile ID, but it must not attempt to create the exposure. `canCreateExternalExposure` must remain false for profile-only states. PR J may add an admin materialize action or a batch materialization workflow.

The matrix shows the intended steady state after PR H. During PR F alone, `case_review_pdf` rows with missing setup must still behave like the current system: `canCreateExternalExposure=false`, because `_require_readiness_creatable(...)` does not exist yet.

Behaviour change visible in PR F:

- Chart QC clinical-case medical-strict versions that have no materialized row currently show as `unsupported` with `EXTERNAL_INPUT_CONTRACT_MISSING`.
- After PR F, if they match `chart_qc.clinical_case.single_pdf.v1`, they should show as `blocked` with `EXTERNAL_PROFILE_NOT_MATERIALIZED`.
- UI copy should say materialization/backfill is required. `canCreateExternalExposure` remains false.

If changing the API shape is risky, add this under a backward-compatible `profile` field and keep existing `status` semantics.

### Tests

Add unit tests for:

- profile match for chart QC clinical case;
- no match for unsupported capability/runtime combinations;
- every enabled profile template passes `ExternalInterfaceV1.model_validate`;
- profile recommendation does not create DB rows;
- chart QC profile-only readiness changes from `unsupported` to `blocked` with `EXTERNAL_PROFILE_NOT_MATERIALIZED`, while create remains disabled;
- expand the existing runtime boundary grep guard so runtime paths have zero reads/imports of:
  - `skill_version_external_interfaces`;
  - `external_interface_profile_service`;
  - external interface metadata;
  - profile metadata.

The guard must cover at least:

- `backend/app/services/general_task_service.py`;
- `backend/app/services/general_agent_runtime_service.py`;
- `backend/app/services/deep_agent_tool_runtime_service.py`;
- `backend/app/services/review_service.py`;
- `backend/app/services/skill_run_service.py` or the current skill-run router equivalent;
- `backend/app/services/skill_snapshot_service.py`;
- `backend/app/api/v1/chat.py`;
- `backend/app/graph/**/*.py`.

### Non-Goals

- No backfill.
- No UI broadening.
- No automatic exposure creation.
- No adapter changes unless a small readiness mapping is unavoidable.

## 7. PR G: Chart QC Clinical Case Profile + Backfill

### Goal

Make eligible chart QC clinical-case skill versions receive concrete external interface rows through a generic profile-backed backfill.

`病历质控0514` is the golden validation sample, but not a hardcoded resolver branch.

### Eligibility Rule

A skill version is eligible for `chart_qc.clinical_case.single_pdf.v1` when all are true:

- skill `capability_type = 'chart_qc'`;
- skill `execution_profile = 'medical_strict'`;
- skill is published or active by the same lifecycle rules the resolver already uses;
- exact skill version is published;
- skill version `runtime_adapter = 'clinical_case'`;
- runtime/bundle status is not explicitly non-ready.

If current data uses `NULL` for `runtime_status` or `bundle_status`, preserve the existing resolver behavior: blank does not block. Do not invent a stricter rule silently inside the backfill.

### Generated External Interface Contract

For each eligible version, write one row to `skill_version_external_interfaces`:

```json
{
  "schema_version": "external-interface/v1",
  "accepts_text": false,
  "accepts_files": true,
  "files_required": true,
  "file_count": {
    "min": 1,
    "max": 1
  },
  "file_policy": {
    "allowed_content_types": ["application/pdf"],
    "max_file_size_bytes": 52428800
  },
  "domain_shape": "case_review",
  "runtime_file_purpose": "case_pdf",
  "result_shape": "case_review_report",
  "caller_supplied_fields": [
    "input.case_name",
    "input.patient_id_masked",
    "input.patient_context",
    "files"
  ],
  "admin_fixed_fields": [
    "skill_id",
    "skill_version_id",
    "selected_skill_ids",
    "kb_doc_ids"
  ]
}
```

This payload must pass `ExternalInterfaceV1.model_validate` as-is. Do not add a second schema version just for chart QC.

For `case_review` shapes, `accepts_text=false` means the public contract does not accept free-form `input.input_text`. The public request may still include structured `input.case_name`, `input.patient_id_masked`, and `input.patient_context`. `admin_fixed_fields` is a documentation hint, not schema-level enforcement; the real guarantee must come from PR H backend validators plus adapter behavior that never lets caller payload override `selected_skill_ids` or `kb_doc_ids`.

### Backfill Script

Add or extend a script, for example:

- `backend/scripts/backfill_external_interface_profiles.py`

Required behavior:

- `--dry-run` by default or strongly encouraged;
- `--profile chart_qc.clinical_case.single_pdf.v1`;
- require either `--skill-id` / `--skill-version-id` or an explicit `--all`;
- optional `--skill-version-id`;
- idempotent;
- does not overwrite an existing row;
- PR G should not implement `--replace`; replacement belongs to the PR I drift response flow after drift reporting exists;
- writes a report under `tasks/`;
- never edits `skill_versions.launch_contract_json`;
- never creates a new skill version.

Relationship to the PR 0 script:

- `backend/scripts/backfill_external_interface_metadata.py` was the capability-driven insurance-appeal pilot script.
- Starting in PR G, profile-driven materialization should live in `backfill_external_interface_profiles.py`.
- Keep the PR 0 script for compatibility, but mark it deprecated in comments/docs. Do not add new capability-specific backfill logic there.

### Required Validation For `病历质控0514`

After backfill, readiness for:

- `skill_id = 6be6d766-3256-4128-9749-39808aaddf08`
- `skill_version_id = 7ff2b03e-430f-4977-b6a4-20e56aafb7ae`

should no longer return only `EXTERNAL_INPUT_CONTRACT_MISSING`.

It may still be blocked by case-review setup, especially KB allowlist. That is acceptable for PR G.

### Tests

Add tests for:

- exact chart QC profile materialization;
- idempotent backfill second run;
- backfill requires explicit `--skill-id`, `--skill-version-id`, or `--all`;
- backfill uses conflict-safe insert behavior such as `ON CONFLICT (skill_version_id) DO NOTHING`;
- existing manual interface row is not overwritten;
- non-chart-QC skill is skipped;
- chart QC with non-`clinical_case` adapter is skipped;
- no launch contract writes, verified by comparing `SELECT skill_version_id, md5(launch_contract_json) FROM skill_versions` before and after backfill;
- no new skill version rows.

## 8. PR H: Case Review Setup Path + Chart QC External Smoke

### Goal

Complete the missing setup path for `case_review_pdf`, so a chart QC clinical-case exposure can actually be created and run safely.

Today the adapter path already expects:

- `selected_skill_ids`;
- `kb_doc_ids`;
- pinned `skill_version_id`;
- one PDF artifact.

But readiness currently blocks `case_review_pdf` with `CASE_REVIEW_KB_ALLOWLIST_REQUIRED`, and the UI/API does not yet offer a complete setup flow.

### Schema Change

PR H must add a minimal artifact-to-imported-file link. This is required before the review path can enforce that an external facade file belongs to the current external run.

Chosen schema:

- add `external_run_artifacts.imported_file_id TEXT`;
- add a partial unique index, for example `uq_external_artifacts_imported_file_id ON external_run_artifacts(imported_file_id) WHERE imported_file_id IS NOT NULL`;
- the existing `idx_external_artifacts_run` plus the partial unique imported-file index should be sufficient for the planned join; do not add another lookup index unless `EXPLAIN` shows it is needed;
- update `backend/app/core/database_pg.py`;
- add an Alembic expand-only migration. Expected revision shape: `20260516_0003`, with `down_revision='20260516_0002'` unless the current Alembic head has changed by implementation time;
- update `external_facade_schema_preflight.py` required-object checks.

Do not add `external_run_id` to `files` in PR H. Do not add `input_files_json` to `review_runs` just for this link. If a foreign key from `imported_file_id` to `files.file_id` is added, it must be reviewed for lock impact; a no-FK V0 with strict service-level join validation is acceptable.

Import behavior:

- `_import_external_artifact_as_file(...)` must update `external_run_artifacts.imported_file_id` after `register_copied_file(...)` succeeds;
- if import fails partway, the artifact row may keep `imported_file_id=NULL`;
- the ownership helper must reject any artifact with `imported_file_id IS NULL`.

Retry semantics:

- Prefer idempotent reuse. If `external_run_artifacts.imported_file_id` is already set and the referenced `files` row is `source_channel='external_facade'`, `owner_user_id` matches the facade user, `lifecycle_status='active'`, and the source file still exists, reuse it and skip a second import.
- If the referenced file is missing, soft-deleted, or fails ownership checks, fail closed by default. Do not silently import a replacement unless the retry path has an explicit repair mode.
- If PR H chooses a repair mode, it must soft-delete the old `files` row and unlink the old disk object best-effort before writing a replacement `imported_file_id`.
- Add a regression test so retrying an external run does not leak imported file orphans.

### Backend Changes

Exposure creation/update must support safe admin-configured runtime options for `case_review_pdf`:

- tenant facade user must exist and be active;
- the chart QC skill must be visible/runnable by the tenant facade user;
- selected skill pin must be the same skill/version being exposed;
- `kb_doc_ids` must be explicitly provided;
- validate KB setup in three separate fail-closed steps:
  - skill-side binding exists: reuse `_assert_kb_bindings_ready(strict_mode=True, allow_case_only=False)` at exposure-create time so the skill has enabled reference KB bindings; do not introduce a profile-specific override in PR H;
  - tenant visibility exists: `resolve_readable_doc_ids(facade_user_id)` must contain every configured `kb_doc_id`;
  - runtime intersection exists: compute `bound_doc_ids = SELECT doc_id FROM skill_kb_bindings WHERE skill_id = ? AND enabled = TRUE AND binding_role = 'reference'`; then require `configured_kb_doc_ids ∩ readable_doc_ids ∩ bound_doc_ids` to be non-empty;
- missing or unreadable KB docs must fail closed;
- caller-supplied request payload must still not be able to override these fields.

Potential implementation:

- keep using `external_skill_exposures.runtime_options_json`;
- add a validator specific to `case_review_pdf`;
- keep `validate_runtime_options_no_internal_keys` for public/internal-key stripping, but allow the admin setup path to write the approved `selected_skill_ids` and `kb_doc_ids`;
- ensure external request `options` cannot override exposure runtime options.
- update `review_service.submit_external_review` so the `review_runs` insert writes `runtime_origin='external_facade'` in the same insert as `external_run_id`;
- tighten `submit_external_review` runtime KB behavior to the same configured/readable/bound intersection used by create-time validation. If the intersection is empty, fail closed before the run is inserted or before the worker can proceed into retrieval.
- add a grep-style single-write-site guard for review-side `runtime_origin='external_facade'`, analogous to the general run chokepoint guard.
- split `review_service._load_files` into internal and external paths:
  - internal review creation paths must use a helper that rejects or filters `source_channel='external_facade'`;
  - `submit_external_review` must use a dedicated helper such as `_load_external_facade_artifact_file(...)`;
  - the external helper must verify `owner_user_id == facade_user_id`, `source_channel == 'external_facade'`, `lifecycle_status='active'`, and that the file belongs to the current `external_run_id` by joining `files.file_id = external_run_artifacts.imported_file_id` and `external_run_artifacts.external_run_id = ?` before it can enter the review runtime.
- update the generated curl/example request for `case_review_pdf` so it does not send `input.input_text`; it should show structured fields such as `case_name`, `patient_id_masked`, and `patient_context`.
- update the existing Skill Detail `External API` tab in PR H, not PR J, so `case_review_pdf` exposes minimal setup controls for `kb_doc_ids` driven by `setup_fields`. The full management page remains PR J.

### Resolver-vs-Create Resolution

PR H must explicitly break the current chicken-and-egg:

- resolver without an existing exposure can only know that `case_review_pdf` needs `kb_doc_ids`;
- create needs the exposure payload to provide those `kb_doc_ids`;
- the exposure does not exist yet, so readiness cannot inspect persisted exposure setup.

Chosen V0 rule:

1. Keep `status='blocked'` with blocker `CASE_REVIEW_KB_ALLOWLIST_REQUIRED` when the skill/version metadata is valid but no setup payload has been validated.
2. Add a create-time helper such as `_require_readiness_creatable(...)`.
3. Creation may proceed only when all blockers are exactly setup-resolvable blockers and the payload includes valid admin runtime setup.
4. For PR H, the only setup-resolvable blocker is `CASE_REVIEW_KB_ALLOWLIST_REQUIRED`.
5. Any other blocker remains fatal.
6. The validated setup is persisted to `external_skill_exposures.runtime_options_json`.
7. Validate-request and run submission use the persisted exposure setup, never caller-provided `kb_doc_ids` or `selected_skill_ids`.

Implementation should use a named registry such as:

```python
SETUP_RESOLVABLE_BLOCKERS = frozenset({"CASE_REVIEW_KB_ALLOWLIST_REQUIRED"})
```

Tests must assert this registry only contains the explicit KB-allowlist blocker in PR H.

This avoids adding a new public `setup_required` status in PR H while still letting creation succeed after admin setup is supplied.

### Readiness Changes

The resolver should distinguish:

- profile and metadata are valid;
- adapter exists;
- tenant facade user is valid;
- case-review setup is missing.

Do not add a broad new status in PR H. Existing `status=blocked` plus clearer blocker details is acceptable, because create-time setup resolution is handled by `_require_readiness_creatable(...)`.

Suggested blocker payload:

```json
{
  "code": "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
  "message": "Configure a tenant KB allowlist before creating this case review exposure.",
  "setup_fields": ["kb_doc_ids"]
}
```

If a valid setup already exists for an exposure detail path, the detail API should show it without leaking private internals.

### Admin Validate-Request

For `case_review_pdf`, validate-request should check:

- request JSON shape;
- exactly one file;
- PDF content type and PDF magic bytes if file bytes are available in this path;
- file size policy;
- readiness and case-review setup;
- no run creation;
- no file import;
- no LLM call.

### Runtime Smoke

Add a chart QC external smoke, initially dry-run by default:

- target `病历质控0514`;
- use one PDF;
- setup validates exposure and KB allowlist;
- real run requires explicit confirmation that LLM credits will be consumed;
- terminal result projection must not contain internal IDs.

### Tests

Add tests for:

- create exposure fails when `case_review_pdf` has no `kb_doc_ids`;
- create exposure fails when KB docs are not visible to facade user;
- create exposure fails when the chart QC skill is not visible/runnable by facade user;
- create exposure succeeds with valid selected skill pin and KB allowlist;
- KB setup validator runs all three checks: skill binding, facade visibility, and readable/bound intersection;
- runtime path `submit_external_review` rejects `kb_doc_ids` outside the selected skill's reference bindings;
- external request cannot override `selected_skill_ids`, `kb_doc_ids`, `runtime_options.selected_skill_ids`, or `runtime_options.kb_doc_ids`;
- adapter passes only admin-configured runtime options into `submit_external_review`;
- `review_runs.runtime_origin` is written as `external_facade` in the external review insert;
- `external_run_artifacts.imported_file_id` is set after artifact import;
- retrying an external run does not leak imported file orphans;
- internal review creation rejects `source_channel='external_facade'` file IDs;
- `submit_external_review` validates external facade file ownership and artifact linkage against `external_run_id`;
- external facade file helper rejects a file ID from another `external_run_id`;
- external facade file helper rejects soft-deleted or non-`active` files;
- grep guard confirms the unfiltered internal `_load_files` pattern is not callable from regular review creation paths;
- `_require_readiness_creatable(...)` only resolves the whitelisted `CASE_REVIEW_KB_ALLOWLIST_REQUIRED` blocker and no other blocker;
- full mock-LLM integration with `LLM_MOCK_MODE=true`: create exposure -> `POST /external/skill-runs` -> worker path -> terminal succeeded -> clean public projection;
- chart QC smoke aborts when `llm_calls_count` exceeds `--llm-calls-max`;
- result projection hides review/file/storage/internal IDs;
- validate-request does not create runs or import files.

Frontend tests:

- case-review setup controls render when the readiness blocker has `setup_fields=["kb_doc_ids"]`;
- the setup form collects `kb_doc_ids` into admin `runtime_options`, not into caller request JSON;
- case-review curl example uses structured `case_name`, `patient_id_masked`, and `patient_context`, not `input_text`.

## 9. PR I: Publish-Time Auto Materialization + Profile Drift Reports

### Goal

Make future eligible published skill versions automatically get their external interface row when they are published, so external API support does not depend on manual backfill every time.

### Publish Hook Topology

When a skill version is published:

1. profile registry evaluates the exact version;
2. if no profile matches, do nothing except optional debug/audit note;
3. if a profile matches and no external interface row exists, insert one row into `skill_version_external_interfaces`;
4. if a row exists, do not overwrite it by default;
5. if the row differs from the current profile template, record drift in a report or audit event, but do not silently change production behavior.

Hook rules:

- The hook lives in the skill publish path, expected near `app/services/skill_service.py` where the exact published skill version is finalized. If the actual publish function is elsewhere, PR I must name the concrete insertion point in its description.
- The hook must run after the main publish operation has succeeded.
- It must not be in the same rollback domain as publishing. A profile bug must not make skill publishing fail.
- Do not introduce an outbox in this plan. Use a best-effort post-publish materialization call with try/except and an admin-visible warning/audit note when it fails.
- Chosen V0 implementation mode: open a fresh short-lived DB connection after the publish transaction has committed, run materialization in that separate transaction, then commit or rollback only the hook transaction. If the current service transaction model makes that impossible, PR I must explicitly document the fallback and use same-connection after-commit mode with isolated try/except plus explicit hook commit/rollback.
- Insert with `ON CONFLICT (skill_version_id) DO NOTHING` or the equivalent existing helper behavior.
- If profile evaluation raises, publish still succeeds.
- If two workers attempt materialization concurrently, one insert wins and the other is a no-op.
- The hook should call the same profile materialization helper used by the backfill script.

### Source Field

Use `source` to preserve provenance. Suggested values:

- `profile_publish_hook:<profile_id>`, for example `profile_publish_hook:chart_qc.clinical_case.single_pdf.v1`;
- `profile_backfill_script:<profile_id>`, for example `profile_backfill_script:chart_qc.clinical_case.single_pdf.v1`;
- `manual`;
- existing values such as `batch1_backfill` should continue to work.

Do not change the schema for profile provenance in PR I. `source` is free text, so the drift report should parse the prefix and profile ID from `source`. Do not add `_profile_id` inside `interface_json`, because `ExternalInterfaceV1` uses `extra="forbid"`.

Parsing rule:

- split `source` on the first `:`;
- if there is no `:`, treat it as a legacy source such as `batch1_backfill` or `manual`;
- legacy/unknown sources should set `profile_version_known=false` in the drift report and must not crash the report.

### Drift Report

Add a read-only script:

- `backend/scripts/report_external_interface_profile_drift.py`

It should show:

- skill/version;
- matched profile;
- materialized row profile ID if stored in the row payload or source metadata;
- whether row exists;
- whether row matches profile output;
- whether the row was generated by an older profile version;
- fields that differ;
- whether the row is manual and should not be overwritten.

The drift report is read-only and writes markdown under `tasks/`; it does not need a new table.

### Drift Response

When drift is detected:

- run the drift report manually after each deploy and at least weekly while profile-driven exposure is being rolled out. It may also be added to staging CI as a read-only report, but no cron/outbox is required in this plan;
- write `tasks/external-interface-profile-drift-YYYY-MM-DD.md`;
- admin/reviewer chooses per row:
  - keep as-is and optionally mark the row as `manual` in a later explicit admin operation;
  - replace through a future `backfill_external_interface_profiles.py --replace --confirm` flow;
- replacement is not part of PR G and must require explicit confirmation;
- before replacement, write the previous row payload to a per-row backup file or an audit row, whichever matches local conventions at implementation time.

### Tests

Add tests for:

- publishing eligible chart QC version writes one external interface row;
- publishing ineligible skill writes none;
- existing manual row is not overwritten;
- existing profile row with same payload remains idempotent;
- profile drift report catches changed template output;
- profile drift report catches profile ID/version drift;
- profile registry exception does not block publish;
- concurrent publish/materialization uses conflict-safe insert behavior;
- publish hook source value includes the concrete profile ID;
- drift report identifies profile version drift via the `source` prefix;
- publish path and drift script do not introduce runtime reads of external interface/profile metadata;
- publish snapshot and runtime launch contract remain unchanged.

## 10. PR J: External APIs Management Page + Broader Profile Rollout

### Goal

Move from a single Skill Detail tab to an admin management view that can answer:

"Which skills can I expose, which are blocked, and why?"

This is where the product starts to feel like "all eligible skills can be externally called", instead of a hidden per-skill operation.

### UI Scope

Add a page, for example:

- `/admin/external/apis`

The exact route can follow existing frontend conventions.

The page should list skill versions or grouped skills with:

- skill name;
- capability type;
- current published version;
- matched profile;
- recommended external API label;
- readiness status;
- blockers;
- tenant;
- existing exposure status;
- active tenant key prefix;
- action: configure, expose, validate request, test run.

### Filters

Minimum filters:

- tenant;
- capability type;
- readiness status;
- profile;
- exposure status;
- search by skill name/code.

### Actions

The page may call existing APIs where possible:

- readiness resolver;
- create/list/detail/update exposure;
- rotate tenant key;
- validate-request.

V0 PR J should not expose archive/delete/bulk archive in the list UI. If an operator must suspend or archive an exposure, use the existing admin update API directly. Bulk archive/delete is a future PR.

Add a batch readiness/list endpoint. This is required, not optional. The current per-skill readiness endpoint performs multiple DB reads per skill; a list page that calls it once per row will not scale.

Batch endpoint requirements:

- it must use the same backend resolver;
- frontend must not duplicate resolver logic;
- response must include enough blocker detail for support.
- query budget: one list page load should use O(rows) in-memory data processing but database round trips should be O(1 + distinct tenants), not N independent resolver request chains. Target shape: one query for skills + versions + interface rows; one query per distinct tenant for facade-user setup if needed; one batched query for install gates; one batched query for exposure collisions;
- frontend must not fire one readiness request per rendered row.

### Bulk Exposure Policy

Do not add "Expose everything" as a one-click action in this PR.

Acceptable:

- bulk dry-run readiness;
- bulk materialization report;
- bulk "show eligible";
- create exposures one at a time with explicit confirmation.

Later bulk exposure can be designed after quotas, key scoping, and support workflows are clearer.

### Broader Profiles

After chart QC is proven, add or prepare additional profiles only when their adapter path is certified:

| Family | Candidate Shape | Required Before Enabled |
| --- | --- | --- |
| `medication_analysis` clinical case | Single PDF Case Review API | dedicated DB audit report proving published versions exist, output projection check, KB setup validation |
| general text skills | Text JSON API | current `general_json_skill` readiness and install gate |
| general PDF skills | File Task API | current `general_file_skill` file policy and install gate |
| table batch skills | future Table Batch API | new adapter, CSV/XLSX validation, result projection |
| directory query skills | future Query API | new adapter, request schema, tenant-scoped retrieval guard |

Unsupported families should be visible as unsupported, not silently hidden.

Every newly enabled profile family after chart QC must have a PR 0-style DB audit/report before it is enabled. Do not enable a profile only because a capability name sounds plausible.

### Minimal Conformance Checks

Because this PR broadens visibility, add a small conformance test set:

- every enabled profile maps to exactly one public adapter;
- every enabled profile has a public label;
- every enabled profile has a file policy if it accepts files;
- every enabled profile has a result projection test;
- no enabled profile requires caller-supplied internal fields;
- admin UI does not send raw `adapter_kind`.

A "result projection test" means: for each enabled adapter/profile, feed the adapter sync/projection layer a mock internal result containing sensitive keys at top level and nested levels, then assert the public result contains none of the denied keys or known internal ID/storage patterns.

### Tests

Frontend:

- renders ready/setup-blocked/unsupported rows;
- does not show raw adapter dropdown;
- create exposure uses resolver-recommended interface;
- case_review setup controls appear only when needed;
- generated curl for file APIs includes multipart and `--max-time 300`;
- real test run still requires explicit LLM-credit confirmation.

Backend:

- list/batch readiness uses resolver;
- batch readiness avoids N per-row resolver HTTP calls and stays within the query budget;
- no runtime metadata reads;
- profile conformance tests pass;
- unsupported families remain unsupported.

## 11. Operational Rollout

Recommended order:

1. Merge PR F first. It should be mostly inert.
2. Merge PR G and run chart QC backfill in dry-run mode.
3. Run PR G backfill for `病历质控0514` only by passing `--skill-id`; the script must require `--skill-id`, `--skill-version-id`, or explicit `--all`.
4. Merge PR H.
5. Configure one tenant KB allowlist for chart QC using a dedicated pilot tenant, recommended `hospital-a-chartqc`, so chart QC key rotation and smoke setup cannot revoke or confuse the insurance-appeal pilot tenant key. If a shared tenant is intentionally used, the smoke doc must warn that tenant-level rotate-key affects every exposure under that tenant.
6. Run dry smoke for `病历质控0514`.
7. Run real smoke only with explicit approval because it consumes LLM credits.
8. After one successful pilot smoke, audit the number of eligible chart QC versions. Then run PR G backfill for all eligible chart QC versions with explicit `--all --profile chart_qc.clinical_case.single_pdf.v1`. `--all` is scoped to the provided `--profile` and must not run without `--profile`. If the eligible version count is greater than 3, smoke at least two distinct chart QC skills before broad exposure creation.
9. Merge PR I to make future publishes automatic.
10. Merge PR J after the admin list page and conformance checks are stable.

Do not turn on broad exposure creation until at least one real chart QC external run reaches terminal state with a clean external result projection.

Chart QC real smoke cost guard:

- default to mock/dry smoke locally;
- real smoke should run once in staging or an explicitly approved local real-LLM run;
- Phase 1 in PR H scope is an observability ceiling, not a hard cost ceiling. The smoke script must track `llm_calls_count`, default `LLM_CALLS_MAX_DEFAULT=50`, and when the count exceeds `--llm-calls-max`, abort smoke polling/reporting and request runtime cancel. Runtime cancellation is best-effort and may not stop in-flight LLM calls;
- the smoke report markdown must include `llm_calls_count`, `llm_calls_max`, `exceeded_max`, `cancel_requested`, `cancel_acknowledged_by_runtime`, and terminal status;
- Phase 2 out of scope: add an LLM-client-level usage counter and threshold-based fail-fast after instrumentation exists;
- do not run chart QC real smoke repeatedly as part of ordinary PR validation.

## 12. Suggested Validation Commands

Backend targeted tests:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_external_exposure_readiness_prA \
  backend.tests.unit.test_external_general_file_skill_prB \
  backend.tests.unit.test_external_admin_exposure_prC \
  backend.tests.unit.test_external_interface_profiles_prF \
  backend.tests.unit.test_external_chart_qc_profile_prG \
  backend.tests.unit.test_external_case_review_setup_prH \
  backend.tests.unit.test_external_case_review_file_boundary_prH \
  backend.tests.unit.test_external_profile_publish_hook_prI \
  backend.tests.unit.test_external_api_management_prJ \
  -v
```

Schema preflight:

```bash
PYTHONPATH=backend python3 backend/scripts/external_facade_schema_preflight.py --format markdown
```

After PR H, schema preflight must also verify `external_run_artifacts.imported_file_id` and its partial unique/index evidence.

Profile dry-run:

```bash
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_profiles.py \
  --profile chart_qc.clinical_case.single_pdf.v1 \
  --skill-id 6be6d766-3256-4128-9749-39808aaddf08 \
  --dry-run
```

Profile materialization for the pilot:

```bash
PYTHONPATH=backend python3 backend/scripts/backfill_external_interface_profiles.py \
  --profile chart_qc.clinical_case.single_pdf.v1 \
  --skill-id 6be6d766-3256-4128-9749-39808aaddf08
```

Validate the chart QC profile payload against the current schema:

```bash
PYTHONPATH=backend python3 - <<'PY'
from app.schemas.external_interface import ExternalInterfaceV1
payload = {
    "schema_version": "external-interface/v1",
    "accepts_text": False,
    "accepts_files": True,
    "files_required": True,
    "file_count": {"min": 1, "max": 1},
    "file_policy": {"allowed_content_types": ["application/pdf"], "max_file_size_bytes": 52428800},
    "domain_shape": "case_review",
    "runtime_file_purpose": "case_pdf",
    "result_shape": "case_review_report",
    "caller_supplied_fields": ["input.case_name", "input.patient_id_masked", "input.patient_context", "files"],
    "admin_fixed_fields": ["skill_id", "skill_version_id", "selected_skill_ids", "kb_doc_ids"],
}
ExternalInterfaceV1.model_validate(payload)
print("ok")
PY
```

Frontend checks:

```bash
cd frontend
npx tsx src/lib/external-facade.test.ts
npm run build
```

Smoke, dry-run first:

```bash
PYTHONPATH=backend python3 backend/scripts/external_chart_qc_smoke.py \
  --skill-id 6be6d766-3256-4128-9749-39808aaddf08 \
  --skill-version-id 7ff2b03e-430f-4977-b6a4-20e56aafb7ae \
  --setup
```

Real smoke must require an explicit flag such as:

```bash
PYTHONPATH=backend python3 backend/scripts/external_chart_qc_smoke.py \
  --skill-id 6be6d766-3256-4128-9749-39808aaddf08 \
  --skill-version-id 7ff2b03e-430f-4977-b6a4-20e56aafb7ae \
  --confirm-real-run
```

## 13. Definition Of Done

This plan is complete when all are true:

1. `病历质控0514` can be exposed through External API without a custom hardcoded resolver branch.
2. The exposure is version-pinned to the exact published skill version.
3. A caller can submit one PDF through `POST /api/v1/external/skill-runs`.
4. Dry smoke completes exposure/setup/readiness validation. It may create or upsert tenant, facade user, install, key, and exposure rows, but it must not create `external_skill_runs`, `general_runs`, `review_runs`, imported files, or call the LLM.
5. Real smoke, when explicitly approved, reaches a succeeded terminal state.
6. External result projection contains no internal IDs or storage details.
7. Existing internal review/general/chat/LangGraph flows do not read external interface/profile metadata.
8. Eligible chart QC published versions can receive materialized interface rows by profile.
9. Future eligible publishes can auto-materialize rows without breaking publish if the profile hook fails.
10. Admin UI can show all visible skill versions as ready, blocked, needs materialization, needs setup, or unsupported.
    - Each state must be reachable in production-like data or test fixtures. PR J may use demo fixtures rather than requiring all five states to exist naturally in one tenant.
11. Unsupported skill families are visible and explain why they cannot be exposed yet.

## 14. Open Questions For Review

Claude should review these carefully:

1. Should profile registry be code-owned only for now, or should profiles have a DB table?
   - Recommendation: code-owned for now. DB-authored profiles would be too powerful until adapter SDK/governance exists.
2. Should exposure creation auto-materialize a missing profile row?
   - Recommendation: no for PR G/H. Materialize explicitly via backfill or publish hook, so the boundary metadata remains auditable.
3. Should readiness add a new `setup_required` status?
   - Recommendation: avoid in PR H. Use `blocked` plus structured setup blockers, and let create-time setup validation resolve only explicitly allowed setup blockers.
4. Where should case-review KB allowlist live?
   - Recommendation: `external_skill_exposures.runtime_options_json` is acceptable if admin validators are strict and caller payload can never override it.
5. Should all chart QC skills be backfilled immediately?
   - Recommendation: first backfill `病历质控0514`, smoke it, then expand to all eligible chart QC versions.
6. What counts as "all skills can be externally called"?
   - Recommendation: all profile-backed eligible skill versions, not every DB row regardless of runtime shape.

## 15. Claude Review Instructions

Please review this plan against the current codebase, not against prior summaries.

Review goals:

1. Confirm whether the five PR split is technically coherent and reviewable.
2. Check whether any step violates the V0.4 invariants listed above.
3. Check whether `case_review_pdf` can safely support `chart_qc.clinical_case.single_pdf.v1` with admin-configured `kb_doc_ids`.
4. Identify any missing schema changes.
5. Identify any unsafe path where external callers could control internal runtime fields.
6. Identify whether publish-time auto-materialization could accidentally alter runtime behavior.
7. Confirm whether the proposed `病历质控0514` path is generic chart QC support, not a one-off special case.

Please report as:

- 总体结论;
- P0/P1/P2/P3 findings;
- 哪些 PR 可以先做，哪些必须等前置条件;
- 建议的最小修正;
- 需要补充的测试或 smoke。
