# v2 Agent Product Profile Contract

Status: **Phase 1 implemented; contract remains canonical**
Schema ID: `agent_product_profile_v1`
Canonical owner: `skills.agent_product_profile_json` only

## 1. Hard decisions

- Agent is a product projection of a Skill: `agent_key = skill_id`. This contract creates no Agent entity, version, draft, publish or approval lifecycle.
- The only new persisted product field is nullable `skills.agent_product_profile_json JSONB`.
- Product Profile owns business-facing copy only. Input schema, output object types, file types, Entry Shell, Runtime, tool authority and version are always read from the version selected by `resolve_runtime_policy` and its resolved contracts.
- No migration, frontend, backend or LLM may generate, translate, truncate, concatenate or infer Product Profile copy. Existing Marketplace copy may be shown to an author as non-authoritative reference, but may not be copied into the profile without an explicit human save.
- `NULL` means no profile. A disabled object is an editable draft. Only a complete valid object may set `agent_enabled=true`.

## 2. JSON Schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "yxdp2://schemas/agent_product_profile_v1",
  "title": "Agent Product Profile v1",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema_version", "agent_enabled"],
  "properties": {
    "schema_version": {
      "const": "agent_product_profile_v1"
    },
    "agent_enabled": {
      "type": "boolean"
    },
    "display_name": {
      "type": "string",
      "minLength": 2,
      "maxLength": 80
    },
    "short_description": {
      "type": "string",
      "minLength": 10,
      "maxLength": 240
    },
    "use_cases": {
      "type": "array",
      "minItems": 1,
      "maxItems": 5,
      "uniqueItems": true,
      "items": {
        "type": "string",
        "minLength": 2,
        "maxLength": 80
      }
    },
    "product_category": {
      "type": "string",
      "enum": [
        "medication_review",
        "clinical_quality",
        "knowledge_assistance",
        "content_creation",
        "data_analysis",
        "workflow_automation",
        "general_productivity",
        "other"
      ]
    },
    "tags": {
      "type": "array",
      "minItems": 0,
      "maxItems": 8,
      "uniqueItems": true,
      "items": {
        "type": "string",
        "minLength": 1,
        "maxLength": 30
      }
    }
  },
  "allOf": [
    {
      "if": {
        "properties": {"agent_enabled": {"const": true}},
        "required": ["agent_enabled"]
      },
      "then": {
        "required": [
          "schema_version",
          "agent_enabled",
          "display_name",
          "short_description",
          "use_cases",
          "product_category",
          "tags"
        ]
      }
    }
  ]
}
```

`tags` is required as a field when enabled, but an empty array is valid. This follows D-04's “fields complete” requirement while preserving the domain model's “0–8 tags” semantics.

## 3. Normalization and stable validation codes

The service may trim leading/trailing Unicode whitespace and reject values that become empty. It must preserve the author's internal wording and ordering. It must not translate, summarize or rewrite text.

| Code | Condition |
|---|---|
| `agent_profile_missing` | Column value is `NULL` |
| `agent_profile_not_object` | JSON value is not an object |
| `agent_profile_unknown_field` | `additionalProperties` is violated |
| `agent_profile_schema_version_invalid` | `schema_version` is absent or not `agent_product_profile_v1` |
| `agent_profile_field_required` | enabled profile lacks a required field |
| `agent_profile_field_type_invalid` | field type is wrong |
| `agent_profile_field_length_invalid` | a string violates its bounds |
| `agent_profile_item_count_invalid` | list violates its item count |
| `agent_profile_duplicate_item` | `use_cases` or `tags` contains duplicates after trim |
| `agent_profile_category_invalid` | category is outside the frozen enum |
| `agent_disabled` | valid profile exists but `agent_enabled=false` |

The Agent exposure projection may collapse validation details to `agent_profile_invalid`, but Admin Diagnostics must also return the precise validation codes and field paths.

## 4. Write and enable permissions

There is no new Agent role.

- Save profile content while disabled: the same owner/admin check used by `_require_skill_authoring_access` and `check_skill_edit`.
- Change `agent_enabled` from `false` to `true`: the actor must be able to perform the existing Skill publish action. Admin may enable; an owner may enable under the current publish policy. If `publish_restricted=true`, the same one-time approval-token rule must be honored and the token consumed atomically with enablement.
- Disable: owner/admin may disable immediately; this removes exposure without changing Skill lifecycle or Published Version.
- Every write updates existing `skills.updated_by` and `skills.updated_at`. Enablement must record the same actor and timestamp as the publish/approval action; no parallel Agent audit identity is introduced.
- Saving Profile never changes `skills.status`, `skill_versions.is_published`, installs, visibility or runtime readiness.

## 5. Exposure gate

`agent_enabled=true` is necessary but never sufficient. Exposure also requires active Published Skill, legal `system/shared/user` visibility, a valid visible relationship, one runnable version returned by `resolve_runtime_policy`, valid Launch Contract/Entry Shell/Output Object Types, ready bundle/runtime, and non-hidden substrate.

Profile validation must run:

1. on profile save;
2. again when enabling;
3. read-only inside Agent exposure diagnostics;
4. again at Agent launch before the runtime resolver result is used.

No read path repairs an invalid profile.

## 6. Run snapshot contract

This is the target contract for the later Agent Workspace/launch slice. Phase 2 Catalog/Detail does not implement `launch_source=agent` and does not write this snapshot.

Only a Run launched with `launch_source=agent` writes the following immutable launch snapshot:

```json
{
  "launch_source": "agent",
  "agent_key": "<skill_id>",
  "agent_profile_snapshot": {
    "schema_version": "agent_product_profile_v1",
    "agent_enabled": true,
    "display_name": "<human-authored>",
    "short_description": "<human-authored>",
    "use_cases": ["<human-authored>"],
    "product_category": "<enum>",
    "tags": []
  },
  "agent_profile_sha256": "<canonical-json-sha256>",
  "resolved_skill_version_id": "<resolver result>",
  "runtime_policy_relationship": "<resolver relationship>"
}
```

Storage uses existing runtime containers:

| Runtime path | Snapshot target |
|---|---|
| General / Workflow / Chat tool run | merge into `general_runs.skill_snapshot_json`; the resolved version remains in `skill_version_snapshot_json` |
| Case review | add to the primary Skill object in `review_runs.selected_skills_json`; do not use `skill_runs_view.skill_version_id`, which is always null for case rows |
| External | external facade remains its own source; if it later launches through Agent mode, the linked internal review/general run owns the snapshot and `internal_run_ref_json` points to it |
| Scheduled | scheduled execution remains a general run; if Agent scheduling is later authorized, the linked `general_runs` row owns the snapshot |

Historical runs are not backfilled from current Profile or current Skill Version. Missing historical fields return `null` plus an availability reason.

## 7. Migration and rollback

Phase 1 forward migration:

```sql
ALTER TABLE skills
ADD COLUMN IF NOT EXISTS agent_product_profile_json JSONB NULL;
```

- No default value and no backfill.
- No Agent table, trigger or copied contract columns.
- No index in Phase 1: historical rows remain `NULL`/disabled and eligibility still requires relational resolver checks. Add an index only after measured query evidence from real Agent demand.
- The application must tolerate `NULL` for all existing Skills and existing code paths must ignore the field.

Operational rollback closes/ignores the Agent/Profile feature and leaves the nullable column in place. Do not drop the column during an incident. A schema rollback that drops the column is allowed only before any authored profile is stored, with a verified backup and separate approval.

## 8. Phase 0 verdict

Contract: **READY FOR REVIEW**.
Production implementation: **COMPLETE IN PHASE 1**. The nullable `skills.agent_product_profile_json` column, validation/persistence service, editor and Admin Exposure Diagnostics are implemented. Historical Skills remain `NULL`/disabled unless a human explicitly authors and saves a Product Profile.
