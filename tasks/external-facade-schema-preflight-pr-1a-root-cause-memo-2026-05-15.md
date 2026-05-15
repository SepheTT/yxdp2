# External Facade Schema Preflight PR -1a Root-Cause Memo

Date: 2026-05-15
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-skill-external-api`
Plan source: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/external-facade-skill-exposure-ui-and-general-file-adapter-plan-2026-05-14.md`

## Scope

This memo records the first read-only PR -1a preflight run. It does not run DDL and does not modify data.

Command:

```bash
PYTHONPATH=backend python3 backend/scripts/external_facade_schema_preflight.py --format markdown
```

## Local Dev Result

Target: `dev`
Database: `pharmacy_review`

Root-cause classification: `partial_migration`

Evidence:

- The existing local database already has the External Skill Facade V0 tables:
  `external_tenants`, `external_api_keys`, `external_skill_exposures`,
  `external_skill_runs`, `external_idempotency_keys`, and `external_run_artifacts`.
- The existing local database already has `general_runs.external_run_id` and
  `review_runs.external_run_id` plus their partial unique indexes.
- The local database is missing `skill_version_external_interfaces`.
- The local database is missing `general_runs.runtime_origin`.
- The local database is missing `review_runs.runtime_origin`.
- The repo's current `database_pg.py` also does not model
  `skill_version_external_interfaces` or the two `runtime_origin` columns.
- Alembic is configured (`backend/alembic/env.py` exists), but this worktree has
  no Alembic revision files and local dev has no `alembic_version` table.

## Root Cause

For local dev, this is not a total missing-facade schema. It is a partial schema state:
External Facade V0 objects exist, while the newer V0.4 objects required by the
general file adapter plan are absent.

For staging/prod, the same script should be run with explicit target DSNs. The
deployment root cause cannot be finalized without knowing whether that target
uses Alembic or `init_db()` as the production schema path:

- If the target uses Alembic, the current absence of revision files means PR -1b
  needs an expand-only Alembic migration.
- If the target relies on `init_db()`, the current image still cannot create the
  V0.4 objects until `database_pg.py` is updated in PR -1b.
- If a target has none of the V0 tables, separately check deployed image age,
  whether startup calls `init_db()`, and whether the DB was restored from an old
  snapshot.

## PR -1b Direction

Use an expand-only schema fix:

- Add `skill_version_external_interfaces`.
- Add `general_runs.runtime_origin TEXT NOT NULL DEFAULT 'internal'`.
- Add `review_runs.runtime_origin TEXT NOT NULL DEFAULT 'internal'`.
- Keep `database_pg.py` and the chosen production migration artifact aligned.
- Re-run `backend/scripts/external_facade_schema_preflight.py` after the fix.

Do not drop any existing external facade data during rollback. A failed preflight
should stop deployment rather than clean up live tables.
