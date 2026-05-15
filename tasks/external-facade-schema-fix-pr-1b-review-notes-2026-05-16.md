# External Facade Schema Fix PR -1b Review Notes

Date: 2026-05-16
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-skill-external-api`
Branch: `codex/external-facade-schema-fix`

## Scope

PR -1b is an expand-only schema fix for External Skill Facade V0.4. It does not
add adapter runtime behavior, metadata backfill, readiness resolver logic, or UI.

## Schema Paths

`runtime_origin` is added through the compatibility migration list in
`database_pg.py` because `general_runs` and `review_runs` are existing tables.
The new `skill_version_external_interfaces` table is registered in SQLAlchemy
metadata and is created by `metadata.create_all()` for dev/init-db deployments.

Production targets that use Alembic should use
`backend/alembic/versions/20260516_0001_external_facade_v04_schema.py`; targets
that intentionally rely on `init_db()` should still run the PR -1a preflight
after deploy to verify that the final schema matches the same required objects.

## Verification Gate

Local dev has been verified with the PR -1a preflight after applying the
expand-only schema SQL and again after running the real Alembic revision through
`alembic upgrade head` from a temporary local Alembic environment. Offline SQL
rendering with `alembic upgrade head --sql` also succeeds.

Staging/prod results must not inherit the local dev conclusion: each target
needs its own DSN preflight before rollout.

Expected post-fix preflight result for a target:

- `code_model_missing_tables=[]`
- `code_model_missing_columns={}`
- `code_model_missing_indexes={}`
- target `root_cause.classification=schema_ok`
- no missing tables, columns, or indexes

If a production target is switching to Alembic for the first time, operators must
decide whether to run `alembic upgrade head` against an empty Alembic history or
stamp an already-migrated schema. Do not silently assume local `init_db()` and
production Alembic have the same state without running preflight.
