# P1-A3 S2a QC Finding DDL Tasklist v1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-p1-a3`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/`

## 0. Scope

This file is the dispatch-level tasklist for S2a only.

Gate-level decision is already made:

- §4.1 canonical persistence = DB path.
- §4.8 chart asset canonical = DB-only.

S2a owns expand-only schema definitions for the canonical QC persistence path:

- `qc_finding`
- `qc_evidence`
- `qc_finding_targets`

S2a does not write runtime persistence code, projection code, compiler code, or E2E fixtures.

## 1. Upstream Constraints

S2a exists because current `backend/app/core/database_pg.py` has no `qc_finding`, `qc_evidence`, or `qc_finding_targets` definitions.

Formal §5.2 constraints:

- Suppressed canonical source is `qc_finding`.
- Suppressed rows use `status='na'` and `verifier_status='suppressed'`.
- `qc_suppressed_log` is forbidden.
- Audit reads should be able to query `qc_finding WHERE verifier_status='suppressed'`.

Inherited hard rules:

- Do not touch the five architecture docs.
- Do not change runtime behavior.
- Do not alter legacy `findings` / `evidence_links` semantics.
- Do not add S2 persistence in this task.
- Do not create `qc_suppressed_log`.

## 2. Implementation Target

Primary file:

- `backend/app/core/database_pg.py`

Existing schema conventions:

- SQLAlchemy Core `Table(...)` definitions are canonical.
- `init_pg_tables()` calls `metadata.create_all(conn)` before running historical `_migrations`.
- New tables are created by metadata in fresh or existing schemas.
- Historical `_migrations` are for table/column fixes, not required for a brand-new table that is in metadata.

Required new tables:

- `qc_finding`
- `qc_evidence`
- `qc_finding_targets`

Required parent links:

- `qc_finding.qc_run_id -> qc_run.qc_run_id`
- `qc_finding.review_run_id -> review_runs.run_id`
- `qc_finding.chart_document_id -> chart_document.chart_document_id`
- `qc_finding.chart_section_id -> chart_section.chart_section_id`
- `qc_finding.source_file_id -> source_file.source_file_id`
- `qc_evidence.qc_finding_id -> qc_finding.qc_finding_id`
- `qc_finding_targets.qc_finding_id -> qc_finding.qc_finding_id`

## 3. Column Contract

`qc_finding` must include fields needed by S2 and S6:

- identity: `qc_finding_id`
- run identity: `qc_run_id`, `review_run_id`
- type/rule: `qc_type`, `rule_id`, `rule_code`, `rule_name`, `rule_summary`
- subject: `subject_type`, `subject_ref`, `chart_document_id`, `chart_section_id`, `source_file_id`, `bundle_fingerprint`
- verdict: `severity`, `status`, `verifier_status`, `suppressed_reason`
- display/audit: `finding_title`, `finding_detail`, `recommended_action`, `confidence`
- suppress audit fields: `pre_suppress_finding_type`, `suppressed_original_reasoning_path`, `suppressed_original_conclusion`, `suppressed_original_recommendation`, `suppressed_by_rule_gate`
- raw payload and timestamps: `finding_payload`, `created_at`, `updated_at`

`qc_evidence` must include:

- identity: `qc_evidence_id`
- parent: `qc_finding_id`
- source anchors: `source_file_id`, `chart_document_id`, `chart_section_id`, `source_kind`, `source_id`, `source_chunk_id`
- quote/page: `page_number`, `quote_text`
- audit payload and timestamp: `evidence_payload`, `created_at`

`qc_finding_targets` must include:

- identity: `qc_finding_target_id`
- parent: `qc_finding_id`
- target anchors: `chart_document_id`, `chart_section_id`, `source_file_id`
- role/payload/timestamp: `target_role`, `target_payload`, `created_at`

## 4. Non-Goals

Do not:

- Insert rows into `qc_finding`.
- Backfill old runs.
- Project rows into legacy `findings`.
- Build report compiler reads.
- Add pass-row enumeration.
- Add a new JSONL path.
- Add `qc_suppressed_log`.

## 5. Acceptance

Merge-gate tests:

- Schema unit test proves all three tables are exported by `database_pg.py`.
- Schema unit test proves required columns exist.
- Schema unit test proves required FK relationships exist.
- Schema unit test proves required indexes exist.
- Schema unit test proves `status` and `verifier_status` constraints exist.
- Schema unit test proves no `qc_suppressed_log` table is present in metadata.
- PostgreSQL DDL compilation succeeds for all three tables.

Manual command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_finding_schema \
  tests.unit.test_chart_assets_schema_documents -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a3/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_asset_populator \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_aggregate_suppressed_filter -v
```

## 6. Review Focus

Reviewers should check:

- The change is expand-only.
- New table names exactly match `qc_finding`, `qc_evidence`, `qc_finding_targets`.
- `verifier_status='suppressed'` can be indexed/queryable.
- FK choices do not require a seeded `qc_rule` row before S2 can persist ER-34.
- `qc_suppressed_log` is not introduced.
- No runtime writer slipped into S2a.

## 7. Rollback

Rollback is limited to:

- Remove the three SQLAlchemy table definitions from `database_pg.py`.
- Remove `backend/tests/unit/test_qc_finding_schema.py`.

