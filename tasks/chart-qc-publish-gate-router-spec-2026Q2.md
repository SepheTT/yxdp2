# Chart QC Publish Gate Router Spec 2026Q2

Status: PR -1 deliverable B
Date: 2026-05-04

This spec defines the PR 2 target shape for replacing the current NL-only publish gate with a unified router. It is based on the call graph in `tasks/chart-qc-publish-call-graph-2026Q2.md`.

## Current Problems

1. `skill_service.publish_version()` currently calls `validate_nl_authored_publish()`, not a unified gate.
2. `publish_gate.py` has two non-NL early returns:
   - `_validate_nl_publish_context()`: `authoring_source != nl_clinical_method_authoring_v1 -> return`
   - `validate_nl_authored_publish()`: same early return at public wrapper level
3. `publish_readiness.py::resolve_publish_readiness()` routes NL to `dryrun_required` and all other authoring sources to `sandbox_required`.
4. `chart_studio.py`, new2 seed scripts, and markdown import can create fake sandbox rows that currently satisfy sandbox readiness.
5. Several paths publish without going through `publish_version()`: `publish_listing()`, `rollback_skill()`, alert promote, markdown import defaults, and bootstrap/demo seed writes.

## New Public Entry

```python
def validate_skill_publish(
    conn,
    skill_id: str,
    version_id: str,
    *,
    caller: str,
    user_id: str,
    is_admin: bool,
    approval_token_id: str | None = None,
    prefetched_version: dict | None = None,
    prefetched_skill: dict | None = None,
) -> None:
    ...
```

Rules:

1. Every production path that can set `skill_versions.is_published=1` must call this function first, or be explicitly classified as internal-only / rollback-only with `record_publish_attempt()`.
2. Unknown `caller` or unknown `authoring_source` rejects closed.
3. The function must always call `record_publish_attempt()` before returning success or raising a gate rejection.

## Caller Enum

Initial caller values:

```text
publish_version_internal
publish_listing
rollback_skill
alert_promote_to_published
consume_approval_token
markdown_import_published
chart_studio_publish
skill_studio_ai_create
skill_studio_ai_iterate
nl_authoring_publish
skills_save_and_publish
bootstrap_seed_publish
markdown_import_publish
materialize_skill_package_publish
```

PR 2 may add endpoint-specific callers if useful, but any new caller must be added to the application-level enum and audit tests.

## Contract Resolution

PR 2 runs before `skill_versions.facts_contract_id` exists. The router therefore resolves contract id in this order:

1. Load raw `facts_contract_json` TEXT from `skill_versions`.
2. Parse with Python `json.loads()`.
3. If parsed object has `contract_id`, use it and set `contract_id_source="json_fallback"`.
4. If missing or invalid, use registry default for the skill review type and set `contract_id_source="registry_default"`.
5. If no contract can be resolved, reject with `decision="rejected_unknown_legacy_contract"` and `contract_id_source="unknown"`.

Do not use PostgreSQL `facts_contract_json->>'contract_id'` while the column is TEXT.

After PR 4a-i:

1. Prefer `skill_versions.facts_contract_id`.
2. Set `contract_id_source="column"`.
3. Retain JSON fallback only during a short migration window, then remove it when the NOT NULL follow-up is complete.

## Router Shape

Pseudo-flow:

```python
def validate_skill_publish(...):
    version = load_version(...)
    skill = load_skill(...)
    ctx = build_publish_context(version, skill, caller=caller)

    try:
        if ctx.caller == "publish_listing":
            return _validate_listing_publish(ctx)
        if ctx.caller in {"rollback_skill", "alert_promote_to_published"}:
            return _validate_internal_transition(ctx)

        if ctx.authoring_source == "nl_clinical_method_authoring_v1":
            return _validate_nl_authored(ctx)
        if ctx.authoring_source == "medical_method_creator_v1":
            return _reject_until_implemented(ctx)
        if ctx.authoring_source == "manual":
            return _validate_legacy_allowlist(ctx)

        raise PublishGateRejected("rejected_authoring_source_unknown")
    finally:
        record_publish_attempt(...)
```

Validator responsibilities:

| validator | allowed use | chart_qc behavior |
|---|---|---|
| `_validate_nl_authored` | NL-authored draft publish | For v2, require real dry-run, hash binding, assertions, and consistency gate. |
| `_validate_legacy_allowlist` | legacy v1/manual only | Requires `legacy_chart_qc_publish_allowlist.yaml` entry, deadline not expired, exit criteria tracked. |
| `_validate_listing_publish` | imported marketplace/listing publish | Default: reject chart_qc by `applicable_review_type=chart_qc_case_review` or `capability_type=chart_qc`. |
| `_validate_internal_transition` | rollback/alert internal transitions | Must not publish draft/internal candidate. Must audit. |
| `_reject_until_implemented` | future source values | Reject closed until a production path is implemented. |

## Readiness Router

`publish_readiness.py::resolve_publish_readiness()` must mirror the same explicit routing principle.

Required behavior:

1. NL authoring -> `dryrun_required`.
2. Legacy allowlisted manual -> legacy readiness validator.
3. Chart studio legacy -> migration validator or reject.
4. Unknown source -> reject; no `else: sandbox_required`.
5. Sandbox readiness must exclude fake rows via `fake_sandbox_blocklist.py`.

## Fake Sandbox Blocklist

New module:

```text
backend/app/services/skill_normalizer/fake_sandbox_blocklist.py
```

Initial constants:

```python
FAKE_SANDBOX_SOURCES = {
    "chart_studio_auto_pass",
    "create_bingli_zhikong_new2",
}

FAKE_SANDBOX_WARNINGS = {
    "static_validation_only_not_real_case_smoke",
    "auto_sandbox_from_markdown_import",
}
```

Readiness logic rejects a sandbox row if:

1. `response_json.source` is in `FAKE_SANDBOX_SOURCES`.
2. Any `response_json.warnings[]` item is in `FAKE_SANDBOX_WARNINGS`.
3. `response_json` has no `source` and the row cannot be proven to come from a real dry-run.

Lint test:

1. Read known writer files: `chart_studio.py`, `create_bingli_zhikong_new2.py`, `skill_service.py`.
2. Assert the known literal source/warning strings above appear in the blocklist.
3. The lint is not a whole-program proof for dynamically composed future strings; new fake writers must update this module in the same PR.

## Audit Helper

New helper:

```python
def record_publish_attempt(
    conn,
    *,
    skill_id: str,
    skill_version_id: str | None,
    caller: str,
    authoring_source: str | None,
    decision: str,
    contract_id_source: str | None,
    contract_id: str | None,
    reject_reason: str | None,
    attempted_by: str | None,
) -> None:
    ...
```

DDL must match existing ID types. Current code uses string IDs, so PR 2 should use `VARCHAR REFERENCES users(user_id)`, not UUID.

`decision` and `contract_id_source` are separate:

```text
decision: allowed | rejected_* | internal_only_promoted
contract_id_source: column | json_fallback | registry_default | unknown
```

## Path-Specific PR 2 Decisions

| path | decision |
|---|---|
| `skill_service.publish_version()` | Replace old NL-only validation with `validate_skill_publish()`. |
| `chart_studio.publish_chart_skill()` | Remove inline fake sandbox. Prefer `410 Gone` for production chart_qc publish; otherwise must call unified gate. |
| `publish_listing()` | Reject chart_qc by review/capability before direct publish, unless platform owner explicitly chooses gate route. |
| `rollback_skill()` | Only allow rollback to versions that previously passed production gate. |
| `resolve_nl_authoring_alert(promote_to_published)` | Do not directly set published for chart_qc; route to publish gate or return "requires publish". |
| `consume_approval_token()` | Verify it only supports already-gated publish; if it can promote, route/audit. |
| markdown import / `_create_general_version()` | Force chart_qc imports to draft; require publish API. |
| bootstrap/demo seeds | Dev/test only or legacy allowlist; no new production chart_qc through seed. |

## Acceptance Tests

PR 2 should include tests proving:

1. Non-NL authoring no longer returns early in `publish_gate.py`.
2. `publish_version()` invokes `validate_skill_publish()`.
3. `publish_readiness()` does not fall back unknown sources to sandbox readiness.
4. Fake sandbox rows with source `chart_studio_auto_pass` are ignored.
5. Fake sandbox rows with source `create_bingli_zhikong_new2` are ignored.
6. Fake sandbox rows with warning `static_validation_only_not_real_case_smoke` are ignored.
7. Fake sandbox rows with warning `auto_sandbox_from_markdown_import` are ignored.
8. `publish_listing()` rejects chart_qc listing publish.
9. Markdown import cannot directly create a production-published chart_qc version.
10. Every success/rejection writes `publish_attempt_audit`.
