# qc_run.execution_path backfill (production runbook)

`init_pg_tables()` only adds the `execution_path` column with a constant
default and a `NOT VALID` CHECK constraint. Both are O(1) on PostgreSQL 11+
so they are safe to run during app startup against a large `qc_run`.

The remaining work — backfill, `SET NOT NULL`, and `VALIDATE CONSTRAINT` —
is **not** done in init because each can take strong locks or scan the full
table. Run it as an explicit migration on production. Sequence:

```sql
-- 1. Backfill in batches (avoid one giant UPDATE).
--    Loop until the affected count drops to zero.
WITH targets AS (
  SELECT qc_run_id
  FROM qc_run
  WHERE execution_path IS NULL
  LIMIT 5000
)
UPDATE qc_run
   SET execution_path = 'v1'
 WHERE qc_run_id IN (SELECT qc_run_id FROM targets);

-- 2. Verify the backfill is complete.
SELECT count(*) FROM qc_run WHERE execution_path IS NULL;
-- expect: 0

-- 3. SET NOT NULL (full-table validation; schedule during low traffic).
ALTER TABLE qc_run ALTER COLUMN execution_path SET NOT NULL;

-- 4. Tighten the CHECK to disallow NULL once SET NOT NULL is in place.
ALTER TABLE qc_run DROP CONSTRAINT IF EXISTS ck_qc_run_execution_path;
ALTER TABLE qc_run
  ADD CONSTRAINT ck_qc_run_execution_path
  CHECK (execution_path IN ('v1','v2_declarative')) NOT VALID;
ALTER TABLE qc_run VALIDATE CONSTRAINT ck_qc_run_execution_path;
```

Fresh DBs (CI / local Docker) skip this entirely: the table starts empty,
so the `NOT NULL` step is a no-op and the constraint is fine in `NOT VALID`
form. Only existing prod databases need to run the steps above.
