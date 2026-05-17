# NL Authoring Retention Sanity Check（2026-05-12）

> Phase -1 output for unified-entry/resource/readiness plan v15.  
> Purpose: verify whether Phase 0a can honestly claim a 90-day `/skills/nl-author` usage audit window.

## Verdict

Phase 0a may proceed, but the audit wording must be **available-window audit**, not an assumed full 90-day audit.

The local database contains NL authoring telemetry rows within the last 90 days, but only a small observed window is present:

- `nl_authoring_events`: 4 rows
- earliest observed `created_at`: `2026-05-04T12:20:37.086179+00:00`
- latest observed `created_at`: `2026-05-05T02:27:43.376770+00:00`
- rows within 90 days: 4
- `nl_authoring_alerts`: 0 rows
- `nl_authoring_mapping_gaps`: 0 rows

## Database Check

Command used:

```bash
backend/.venv/bin/python - <<'PY'
import sys
sys.path.insert(0, 'backend')
import psycopg
from app.core.config import get_settings

with psycopg.connect(get_settings().pg_dsn, connect_timeout=2) as conn:
    with conn.cursor() as cur:
        for table in ['nl_authoring_events', 'nl_authoring_alerts', 'nl_authoring_mapping_gaps']:
            cur.execute('SELECT to_regclass(%s)', (table,))
            if cur.fetchone()[0] is None:
                print(table, 'missing')
                continue
            cur.execute(
                f"SELECT count(*), min(created_at), max(created_at), "
                f"count(*) FILTER (WHERE created_at::timestamptz >= now() - interval '90 days') "
                f"FROM {table}"
            )
            print(table, cur.fetchone())
PY
```

## Schema / Retention Findings

Code anchors:

- `backend/app/core/database_pg.py` creates `nl_authoring_events`, `nl_authoring_mapping_gaps`, and `nl_authoring_alerts`.
- `backend/app/services/skill_normalizer/alerting.py`, `restriction.py`, and `metrics.py` write/read these tables.
- `database_pg.py` creates `v_nl_authoring_quality`, `v_nl_authoring_mapping_gaps`, and `v_nl_authoring_evidence_link_monitor` views.

No automatic deletion or TTL cleanup specific to `nl_authoring_events`, `nl_authoring_alerts`, or `nl_authoring_mapping_gaps` was found by repository search. Therefore the observed short window is likely caused by limited local data, not an explicit retention policy.

Search used:

```bash
rg -n "DELETE FROM nl_authoring|nl_authoring_.*DELETE|TTL|retention|cleanup|created_at <|interval.*nl_authoring" \
  backend/app/services backend/app/core/database_pg.py backend/tests -S
```

## Phase 0a Guidance

Phase 0a should report:

1. the exact available data window,
2. created/published skill counts derived from available rows and skill tables,
3. alert/restriction counts from the same available window,
4. ProductRegistry equivalence using script output plus manual sample,
5. a clear caveat that this local sanity check does not prove production telemetry retention.

Do not write "90-day audit complete" unless the target environment proves 90 days of retained rows.
