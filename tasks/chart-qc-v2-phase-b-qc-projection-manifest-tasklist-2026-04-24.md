# Phase B QC Projection Manifest DDL Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-phase-b`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-b/`

## 0. Scope

This file is the dispatch-level tasklist for Phase B only.

Roadmap anchors: `tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` §2 lines 68-85 places Phase B as standalone `Projection Manifest DDL`; §3 lines 112-122 defines the scope; §6 lines 270-271 locks D3/D4 context.

Gate-level decisions for this tasklist are locked in §8: D-B-1 chooses Scheme A, D-B-2 chooses FK delete behavior, and D-B-3 chooses index coverage.

Phase B owns only expand-only schema work:

- Add one SQLAlchemy Core `Table(...)` definition in `backend/app/core/database_pg.py`.
- Add `backend/tests/unit/test_qc_projection_manifest_schema.py`.
- Confirm the table is covered by the existing `init_pg_tables()` metadata creation path.

Phase B is positioned after P1-A3 S2a canonical QC table DDL and before any new catalog or runtime writer work. It does not insert manifest rows, build compiler/projection code, or change live output.

## 1. Upstream Constraints

Canonical DDL source:

- `tasks/formal-vs-content-qc-execution-2026-04-22.md` §6.5.2b lines 594-608 introduces `qc_projection_manifest`; lines 610-652 sketch the single-transaction projection algorithm and manifest upsert.
- Do not copy the old flag spelling in `tasks/formal-vs-content-qc-execution-2026-04-22.md` lines 589-592; `tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` §1 line 64 and §6 line 271 establish `CHART_QC_PROJECT_TO_REVIEW_RUNS` as the correct name. This task does not edit flags.

Legacy migration context:

- `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §4 line 250 lists `qc_projection_manifest` DDL as the first part of step 6.
- `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §7 line 317 maps the prerequisite to `tasks/formal-vs-content-qc-execution-2026-04-22.md` §6.5.2b lines 594-608.
- `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §8 lines 346-353 requires the manifest to support `kind IN ('primary','shadow')` and post-persist apples-to-apples diff semantics.

Current code anchors: `backend/app/core/database_pg.py` lines 601-604 define `review_runs.run_id`; lines 636-640 define the actual `qc_run.qc_run_id` primary key; line 1703 calls `metadata.create_all(conn)`. `backend/tests/unit/test_qc_finding_schema.py` lines 10-146 and `tasks/chart-qc-v2-p1-a3-s2a-qc-finding-ddl-tasklist-2026-04-24.md` lines 7-159 set the schema-test depth.

Inherited hard rules:

- Expand-only: do not alter existing tables such as `qc_finding`, `qc_run`, `chart_document`, `review_runs`, `findings`, or `evidence_links`.
- `review_runs.run_id` is already the FK target; do not create a replacement parent table or key.
- `qc_run.qc_run_id` is the FK target for `last_qc_run_id`; do not rename or widen `qc_run`.
- Do not change runtime behavior or doctor-visible output.

## 2. Implementation Target

Primary production file: `backend/app/core/database_pg.py`

Required test file: `backend/tests/unit/test_qc_projection_manifest_schema.py`

Implementation shape:

- Define `qc_projection_manifest = Table(...)` using SQLAlchemy Core metadata, near the existing QC table block, preferably after `qc_run` and before `qc_finding`.
- Do not add raw SQL to `_migrations`; this is a brand-new metadata table, and `metadata.create_all(conn)` already creates metadata tables in `init_pg_tables()`.
- Use two `Column(..., primary_key=True)` declarations to form the composite PK; do not add a `PrimaryKeyConstraint` import.
- Mirror `test_qc_finding_schema.py`: import metadata/table symbols, inspect SQLAlchemy objects directly, compile PostgreSQL DDL with `CreateTable`, and smoke-check `init_pg_tables()` wiring without requiring a live database.

## 3. Column Contract

Table name: `qc_projection_manifest`

Exported symbol: `qc_projection_manifest`

Columns:

| Column | Type | Nullable | Default | Key / FK / Check |
|---|---|---:|---|---|
| `review_run_id` | `String` | no | none | composite PK part 1; `ForeignKey("review_runs.run_id", ondelete="CASCADE")` |
| `kind` | `String` | no | none | composite PK part 2; `CheckConstraint("kind IN ('primary','shadow')", name="ck_qc_projection_manifest_kind")` |
| `last_qc_run_id` | `String` | no | none | `ForeignKey("qc_run.qc_run_id", ondelete="RESTRICT")` |
| `projected_finding_ids` | `JSONB` | no | none | JSON array of legacy `findings.finding_id` values written by projection |
| `projected_evidence_ids` | `JSONB` | no | none | JSON array of legacy `evidence_links.evidence_id` values written by projection |
| `projected_at` | `DateTime(timezone=True)` | no | `text("now()")` | timestamp of the manifest write |

Primary key:

- Composite primary key: `(review_run_id, kind)`.
- Reason: one `review_run_id` must be able to hold both `kind='primary'` and `kind='shadow'` rows without conflict.

Indexes:

- Required explicit index: `Index("idx_qc_projection_manifest_last_qc_run", "last_qc_run_id")`.
- Do not add a standalone `idx_qc_projection_manifest_kind`; global `primary` / `shadow` counts are low-cardinality aggregates, and exact manifest lookup is already covered by the composite primary key.

## 4. Non-Goals

Do not:

- Create `backend/app/qc_report/compiler.py`.
- Create `backend/app/qc_report/projection.py`.
- Insert, upsert, backfill, or otherwise write any `qc_projection_manifest` row.
- Write `kind='shadow'` or `kind='primary'` runtime rows.
- Change default values for `CHART_QC_COMPILER`, `CHART_QC_PROJECT_TO_REVIEW_RUNS`, `CHART_QC_NEW_CATALOG`, `CHART_QC_CATALOG_SHADOW_EVAL`, `CHART_QC_READ_SOURCE`, or `CHART_QC_RULE_GATE_V2`.
- Modify `_persist_findings`, `finalize_run`, projection code, or any runtime write path.
- Modify the five architecture documents.
- Modify legacy `findings`, `evidence_links`, or `findings.jsonl` semantics.
- Create `qc_suppressed_log`.
- Change `_call_llm_raw_messages` signature.
- Add any `from app.graph.nodes...` import inside the `qc_verifier/` package.
- Modify existing `qc_finding`, `qc_evidence`, `qc_finding_targets`, `qc_run`, `chart_document`, or `review_runs` schema.

## 5. Acceptance

Merge-gate tests:

- Schema unit test proves `qc_projection_manifest` is exported and present in `metadata.tables`.
- Schema unit test proves all required columns exist and match §3 for type, nullable, default, FK, and check behavior.
- Schema unit test proves the primary key columns are exactly `review_run_id` and `kind`, in that order.
- Schema unit test proves `kind` is non-nullable and has no server default; every writer must specify `primary` or `shadow`.
- Schema unit test proves FK targets and `ondelete`: `review_runs.run_id` / `CASCADE`, `qc_run.qc_run_id` / `RESTRICT`.
- Schema unit test proves `projected_finding_ids` and `projected_evidence_ids` are PostgreSQL `JSONB`.
- Schema unit test proves `ck_qc_projection_manifest_kind` allows only `primary` / `shadow` by inspecting the constraint SQL, and `idx_qc_projection_manifest_last_qc_run` exists.
- Schema unit test proves PostgreSQL DDL compilation succeeds and `init_pg_tables()` can reach `metadata.create_all(conn)` with this table in metadata, without a raw migration.
- Schema unit test proves no `qc_suppressed_log` table is introduced.

Manual command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-b/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_projection_manifest_schema -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-b/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_finding_schema \
  tests.unit.test_qc_finding_persistence \
  tests.unit.test_chart_assets_schema_documents \
  tests.unit.test_chart_qc_p1a3_e2e_acceptance \
  tests.unit.test_chart_qc_flag_defaults -v
```

## 6. Review Focus

Reviewers should check:

- The change is expand-only and only adds one metadata table plus one schema test file.
- `last_qc_run_id` references the landed key `qc_run.qc_run_id`, not the formal draft's `qc_run(id)`.
- `review_run_id` keeps `ON DELETE CASCADE`; `last_qc_run_id` uses explicit `ON DELETE RESTRICT`.
- The composite primary key allows same-run `primary` and `shadow` manifests to coexist.
- The `kind` check constraint, `NOT NULL`, and no-default semantics are clear and tested.
- No runtime writer, manifest insert, flag flip, compiler, projection, or graph-node change slipped in.
- Existing legacy output tables and JSONL semantics are untouched.
- The test depth matches `test_qc_finding_schema.py`, including metadata export, FK, JSONB, constraint, index, and PostgreSQL DDL checks.

## 7. Rollback

Rollback is limited to:

- Remove the `qc_projection_manifest` SQLAlchemy table definition from `backend/app/core/database_pg.py`.
- Remove `backend/tests/unit/test_qc_projection_manifest_schema.py`.

## 8. Decisions Ledger

| ID | Decision | Rationale | Implementation lock |
|---|---|---|---|
| D-B-1 | Choose Scheme A: include `kind` now, with no server default. | `tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` §3 line 144 and `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §8 lines 346-353 already require `primary` / `shadow` manifest semantics. No default prevents shadow writers from silently falling back to `primary`. | Add `kind String NOT NULL`, `ck_qc_projection_manifest_kind`, and composite PK `(review_run_id, kind)`. Consequence note only: future projection code must read `WHERE review_run_id = %s AND kind = 'primary'` and upsert `ON CONFLICT (review_run_id, kind)`; Phase B does not implement or edit that code. |
| D-B-2 | Use `ON DELETE CASCADE` for `review_run_id`; use explicit `ON DELETE RESTRICT` for `last_qc_run_id`. | The manifest is owned by `review_runs`, but it must not silently outlive or lose its referenced `qc_run`. This is stricter and more explicit than existing implicit `qc_*` FKs because the manifest is an audit/idempotency ledger. | `ForeignKey("review_runs.run_id", ondelete="CASCADE")`; `ForeignKey("qc_run.qc_run_id", ondelete="RESTRICT")`. |
| D-B-3 | Do not add a single-column `kind` index. | `kind` has only two values, and exact operational lookup is `(review_run_id, kind)`. A standalone low-cardinality index is not part of Phase B's contract. | Add only `idx_qc_projection_manifest_last_qc_run`; rely on the composite PK for exact lookup. |
