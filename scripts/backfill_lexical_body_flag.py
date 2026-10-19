#!/usr/bin/env python3
"""Install and backfill retrieval_chunks.lexical_body_in_search (round 7).

Only adds: one nullable column, a trigger that derives it on every write, and
three indexes built CONCURRENTLY. The backfill updates only that column, in
small keyset batches, each in its own short transaction, and only for rows
where it is still NULL, so it can be interrupted and re-run at any time. It
reads chunk_text/search_text to compute the value and changes no other column.
No row text is printed.

  python scripts/backfill_lexical_body_flag.py --dry-run
  python scripts/backfill_lexical_body_flag.py --ddl-only
  python scripts/backfill_lexical_body_flag.py [--batch-size 2000] [--skip-indexes] [--analyze | --vacuum]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def _installed(conn, table: str, schema: str) -> bool:
    from app.retrieval import pg_fts
    row = conn.execute(
        """SELECT p.prosrc,
                  EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass(%(t)s)
                           AND attname = %(c)s AND NOT attisdropped) AS has_column,
                  EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = to_regclass(%(t)s)
                           AND tgname = %(g)s AND NOT tgisinternal AND tgenabled = 'O') AS has_trigger
           FROM (SELECT 1) AS one LEFT JOIN pg_proc p ON p.oid = to_regprocedure(%(f)s)""",
        {"t": table, "c": pg_fts.BODY_FLAG_COLUMN, "g": pg_fts.BODY_FLAG_TRIGGER,
         "f": f"{schema}.{pg_fts.BODY_FLAG_FUNCTION}()"},
    ).fetchone()
    return bool(row["has_column"] and row["has_trigger"]
                and (row["prosrc"] or "").strip() == pg_fts.BODY_FLAG_BODY)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-size", type=int, default=2000)
    parser.add_argument("--lock-timeout", default="5s")
    parser.add_argument("--dry-run", action="store_true", help="report state only")
    parser.add_argument("--ddl-only", action="store_true", help="install column and trigger, no backfill")
    parser.add_argument("--skip-indexes", action="store_true")
    parser.add_argument("--analyze", action="store_true", help="ANALYZE the table at the end")
    parser.add_argument("--vacuum", action="store_true", help="VACUUM (ANALYZE) the table at the end")
    args = parser.parse_args(argv)
    batch = max(1, min(int(args.batch_size), 20000))

    from app.retrieval import pg_fts
    table, schema = pg_fts._table_name(), pg_fts._schema_name()
    ddl, index_ddl = pg_fts.body_flag_ddl(table, schema)
    conn = pg_fts._connect()
    conn.autocommit = True
    try:
        installed = _installed(conn, table, schema)
        total = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        if args.dry_run:
            pending = (conn.execute(f"SELECT count(*) AS n FROM {table} WHERE {pg_fts.BODY_FLAG_COLUMN} IS NULL")
                       .fetchone()["n"] if installed else total)
            print(f"installed={installed} rows={total} pending={pending}")
            return 0
        if not installed:
            # Column, function and trigger in one short transaction: no write
            # can change the texts between the column appearing and the trigger.
            with conn.transaction():
                conn.execute("SELECT set_config('lock_timeout', %s, true)", [args.lock_timeout])
                for statement in ddl:
                    conn.execute(statement)
            print("installed column, function and trigger")
        if args.ddl_only:
            return 0
        pending = conn.execute(
            f"SELECT count(*) AS n FROM {table} WHERE {pg_fts.BODY_FLAG_COLUMN} IS NULL").fetchone()["n"]
        print(f"rows={total} pending={pending} batch={batch}")
        started, done, last = time.monotonic(), 0, ""
        while True:
            # Keyset over the primary key; each batch is its own transaction.
            # The trigger (column is in its UPDATE OF list) derives the same value.
            rows = conn.execute(
                f"""WITH picked AS (
                      SELECT chunk_id FROM {table}
                      WHERE chunk_id > %s AND {pg_fts.BODY_FLAG_COLUMN} IS NULL
                      ORDER BY chunk_id LIMIT %s FOR UPDATE SKIP LOCKED)
                    UPDATE {table} AS t
                       SET {pg_fts.BODY_FLAG_COLUMN} = COALESCE(position(t.chunk_text IN t.search_text), 0) > 0
                      FROM picked WHERE t.chunk_id = picked.chunk_id
                    RETURNING t.chunk_id""",
                [last, batch],
            ).fetchall()
            if not rows:
                break
            done += len(rows)
            last = max(row["chunk_id"] for row in rows)
            elapsed = time.monotonic() - started
            print(f"updated={done} remaining~{max(pending - done, 0)} elapsed_s={elapsed:.1f}", flush=True)
        left = conn.execute(
            f"SELECT count(*) AS n FROM {table} WHERE {pg_fts.BODY_FLAG_COLUMN} IS NULL").fetchone()["n"]
        print(f"backfill done updated={done} still_null={left} seconds={time.monotonic() - started:.1f}")
        if not args.skip_indexes:
            for statement in index_ddl:
                name = statement.split("IF NOT EXISTS ", 1)[1].split()[0]
                invalid = conn.execute(
                    """SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE c.relname = %s AND n.nspname = %s AND NOT i.indisvalid""",
                    [name, schema]).fetchone()
                if invalid:  # an interrupted CONCURRENTLY build leaves an invalid index
                    conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {schema}.{name}")
                t0 = time.monotonic()
                conn.execute(statement)
                print(f"index {name} ready seconds={time.monotonic() - t0:.1f}")
        if args.vacuum:
            # The backfill leaves one dead version per row; VACUUM does not
            # block reads or writes (autovacuum would get there later).
            t0 = time.monotonic()
            conn.execute(f"VACUUM (ANALYZE) {table}")
            print(f"vacuumed seconds={time.monotonic() - t0:.1f}")
        elif args.analyze:
            conn.execute(f"ANALYZE {table}")
            print("analyzed")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
