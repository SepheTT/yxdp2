# Chart QC Publish Call Graph Audit 2026Q2

Status: PR -1 deliverable A
Date: 2026-05-04
Branch: `codex/chart-qc-pr-minus-1`

This file is the code-fact audit for every currently known path that can publish, unpublish, or otherwise influence `skill_versions.is_published`. It is intentionally narrow: it does not implement the new gate. PR 2 must use this file as the input map for `validate_skill_publish()`.

## Commands Run

```bash
rg "publish_version\(" backend/app --glob '!*.bak'
rg "UPDATE skill_versions SET is_published|SET is_published = 1|SET is_published = 0|is_published=not materialize_package|is_published=True|publish_version\(" backend/app backend/scripts --glob '!*.bak'
rg "is_published\s*=\s*1|is_published\s*=\s*True|SET is_published\s*=\s*1" backend/scripts backend/migrations backend/tests backend/app/scripts 2>/dev/null
rg "chart_studio_auto_pass|create_bingli_zhikong_new2|static_validation_only_not_real_case_smoke|auto_sandbox_from_markdown_import|sandbox_runs|resolve_publish_readiness" backend/app backend/scripts --glob '!*.bak'
```

Directory status for the bootstrap/test grep:

| Directory | Status |
|---|---|
| `backend/scripts/` | present |
| `backend/tests/` | present |
| `backend/migrations/` | directory_missing |
| `backend/app/scripts/` | directory_missing |

## Summary

| Category | Count | Notes |
|---|---:|---|
| `publish_version()` direct callers | 10 | Includes the function definition plus 9 external callers in app/scripts. |
| production `direct_write` groups | 7 | `publish_version`, `publish_listing`, `rollback_skill`, alert promote, markdown import, bootstrap seed, test fixture writes. |
| `read_filter` / resolver reads | many | Queries selecting currently published versions; not PR 2 write targets. |
| `fixture_insert` / `test_only` | 4 known direct test writes | `backend/tests/unit/test_sample_skill_bootstrap.py`. |
| `directory_missing` | 2 | `backend/migrations`, `backend/app/scripts`. |

## `publish_version()` Callers

| file:line | caller | current gate state | PR 2 disposition |
|---|---|---|---|
| `backend/app/services/skill_service.py:2220` | `publish_version()` service function | Chokepoint for most skill publishes, but currently calls `validate_nl_authored_publish()` and then `resolve_publish_readiness()`. | Replace old call with `validate_skill_publish()`. Keep actual `UPDATE is_published` here after gate passes. |
| `backend/app/api/v1/skills.py:507` | `save_and_publish_version()` inline editor | Routes through `publish_version()`. | Covered once `publish_version()` is switched to unified gate. Caller value: `skills_save_and_publish`. |
| `backend/app/api/v1/skills.py:539` | `publish_skill_version()` public publish endpoint | Routes through `publish_version()`. | Covered once `publish_version()` is switched to unified gate. Caller value: `publish_version_internal` or endpoint-specific `skills_publish`. |
| `backend/app/api/v1/chart_studio.py:943` | `publish_chart_skill()` | Creates inline fake sandbox before calling `publish_version()`. | Delete fake sandbox block. Then either route through unified gate or return `410 Gone` for production chart studio publish. Caller value: `chart_studio_publish`. |
| `backend/app/api/v1/skill_studio.py:1399` | AI create flow | Routes through `publish_version()`. | Covered by unified gate; ensure chart_qc cannot bypass via skill studio create. Caller value: `skill_studio_ai_create`. |
| `backend/app/api/v1/skill_studio.py:1602` | AI iterate flow | Routes through `publish_version()`. | Covered by unified gate; ensure chart_qc cannot bypass via skill studio iterate. Caller value: `skill_studio_ai_iterate`. |
| `backend/app/services/skill_normalizer/pipeline.py:1018` | NL authoring publish | Routes through `publish_version()`. | Covered by unified gate. Caller value: `nl_authoring_publish`. |
| `backend/scripts/phase4_persist_chart_qc_authoring.py:151` | chart_qc authoring persistence script | Routes through `publish_version()`. | Treat as bootstrap/script caller. Production chart_qc publish only allowed if unified gate passes; otherwise dev/test only. Caller value: `bootstrap_seed_publish` unless promoted to a first-class maintenance path. |
| `backend/scripts/create_bingli_zhikong_new2.py:787` | new2 script | Inserts fake sandbox then calls `publish_version()`. | Production use must be retired or legacy allowlist only; fake sandbox source/warning must be rejected by readiness. Caller value: `bootstrap_seed_publish`. |
| `backend/scripts/publish_stroke_review_0413_v130.py:492` and siblings `v131/v132/v133` | stroke publish scripts | Route through `publish_version()`. | Non-chart_qc scripts; still must pass unified gate if used in production. Caller value: `bootstrap_seed_publish` or script-specific follow-up if kept. |

## Direct Write Groups

| file:line | writer type | `hit_kind` | production reachable? | chart_qc allowed? | disposition | follow-up PR |
|---|---|---|---|---|---|---|
| `backend/app/services/skill_service.py:2378` | unpublish old versions in `publish_version()` | `direct_write` | yes | yes, after gate | Keep after `validate_skill_publish()` passes. | PR 2 |
| `backend/app/services/skill_service.py:2384` | publish target version in `publish_version()` | `direct_write` | yes | yes, after gate | Keep only behind `validate_skill_publish()`. | PR 2 |
| `backend/app/services/skill_service.py:2637` | unpublish old versions in `publish_listing()` | `direct_write` | yes, listing endpoint | no by default | Add skill lookup of `applicable_review_type/capability_type`; reject chart_qc listing publish, or call gate with `caller=publish_listing` and reject non-NL chart_qc. | PR 2 |
| `backend/app/services/skill_service.py:2644` | publish imported listing version | `direct_write` | yes, listing endpoint | no by default | Same as above. | PR 2 |
| `backend/app/services/skill_service.py:2440` | rollback unpublish current versions | `direct_write` | yes | only rollback-only | Restrict to versions that previously passed production gate; write `publish_attempt_audit`. Do not allow draft -> published. | PR 2 |
| `backend/app/services/skill_service.py:2441` | rollback publish target version | `direct_write` | yes | rollback-only | Same as above. | PR 2 |
| `backend/app/services/skill_normalizer/restriction.py:382` | `resolve_nl_authoring_alert(action=promote_to_published)` promotes previous version | `direct_write` | admin/internal alert path | not as direct write | Remove direct production promote for chart_qc; route to publish gate or return "requires publish". Always audit caller `alert_promote_to_published`. | PR 2 |
| `backend/app/services/skill_normalizer/restriction.py:341` | `consume_approval_token()` demotes current version | `direct_write` | only as part of restriction flow | n/a | Confirm whether this only supports already-gated publish. If any publish promotion exists, route/audit; demotion itself is not a publish allow path. | PR 2 |
| `backend/app/services/skill_service.py:1639` | `import_skill_from_markdown()` passes `is_published=not materialize_package` | `direct_write` | yes for markdown import | no direct chart_qc publish | For `applicable_review_type=chart_qc_case_review`, force `is_published=False` and require publish API. Caller value: `markdown_import_publish`. | PR 2 |
| `backend/app/services/skill_service.py:1710` | `_create_general_version()` default `is_published=True` | `direct_write` function default | yes through callers | no direct chart_qc publish | Audit all callers; PR 2 should avoid relying on default for production chart_qc. | PR 2 |
| `backend/app/services/bootstrap.py:529` | sample skill seed insert includes `is_published` column | `direct_write` | startup/bootstrap dependent | dev/demo only unless owner approves | Production chart_qc bootstrap must be disabled or legacy allowlisted. Caller value: `bootstrap_seed_publish`. | PR 2 |
| `backend/app/services/bootstrap.py:580` | sample skill seed update sets `is_published = %s` | `direct_write` | startup/bootstrap dependent | dev/demo only unless owner approves | Same as above. | PR 2 |
| `backend/app/services/bootstrap.py:702` | chart platform demo skill insert includes `is_published` column | `direct_write` | startup/bootstrap dependent | legacy/demo only | This includes chart_qc demo assets. Treat as legacy/demo; no new production chart_qc through bootstrap. | PR 2 |
| `backend/app/services/bootstrap.py:1182` | additional bootstrap skill insert includes `is_published` column | `direct_write` | startup/bootstrap dependent | dev/demo only unless owner approves | Same as above. | PR 2 |
| `backend/tests/unit/test_sample_skill_bootstrap.py:392` | test fixture insert | `fixture_insert` | no | test only | No PR 2 production handling. Keep tests updated if bootstrap behavior changes. | test follow-up |
| `backend/tests/unit/test_sample_skill_bootstrap.py:441` | test fixture update sets `is_published=1` | `fixture_insert` | no | test only | No PR 2 production handling. Keep tests updated if bootstrap behavior changes. | test follow-up |

## Read Filters / Non-writer Hits

Examples:

| file:line | `hit_kind` | action |
|---|---|---|
| `backend/app/services/skill_run_service.py:*` | `read_filter` | No PR 2 publish handling; these resolve currently published versions. |
| `backend/app/graph/nodes/load_skill_version.py:468/498/566` | `read_filter` | Runtime selection reads published versions; no direct publish. |
| `backend/scripts/backfill_phase1_skill_canonical.py:60` | `read_filter` | Backfill ordering only. |
| `backend/scripts/backfill_skill_snapshots.py:19` | `read_filter` | Snapshot backfill only. |
| `backend/scripts/phase4_persist_chart_qc_authoring.py:34/111/124` | `read_filter` | Reads current published version before script creates/publishes via `publish_version()`. |

## Fake Sandbox Readiness Sources

| file:line | source/warning | current effect | PR 2 disposition |
|---|---|---|---|
| `backend/app/api/v1/chart_studio.py:915` | `source=chart_studio_auto_pass` | Counts as sandbox pass today via `resolve_publish_readiness()`. | Block in `fake_sandbox_blocklist.py`; delete inline creation. |
| `backend/scripts/create_bingli_zhikong_new2.py:707-710` | `source=create_bingli_zhikong_new2`, warning `static_validation_only_not_real_case_smoke` | Counts as sandbox pass today. | Block by source and warning. |
| `backend/app/services/skill_service.py:736` | warning `auto_sandbox_from_markdown_import`, no `source` | Counts as sandbox pass after auto sandbox creation. | Block by warning and no-source fallback unless proven true dry-run. |
| `backend/scripts/publish_stroke_review_0413_v130.py:476` and sibling scripts | script-created sandbox rows | Potential script smoke. | Non-chart_qc today; PR 2 should classify as `bootstrap_seed_publish` and prevent chart_qc production use unless gated. |

## PR 2 Implementation Notes

1. `validate_skill_publish()` must be the only production publish gate for skill versions.
2. `publish_version()` should keep the final `UPDATE is_published` writes, but only after `validate_skill_publish()` passes.
3. `publish_listing()` must either reject chart_qc or call `validate_skill_publish(caller="publish_listing")`; default is reject chart_qc listing publish.
4. Markdown import must never create a production-published chart_qc version. Force draft for chart_qc and require publish API.
5. Alert promote must not directly write published state for chart_qc.
6. Bootstrap/demo seed direct writes must be dev/test-only or legacy allowlisted; they must not create new production chart_qc skills.
7. `resolve_publish_readiness()` must reject fake sandbox rows by source, warning, and missing-source fallback.
