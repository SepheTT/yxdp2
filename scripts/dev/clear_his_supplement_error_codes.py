#!/usr/bin/env python3
"""Count stale published HIS supplement errors; --apply clears only error_code.

Uses local Unix peer authentication. No application/config imports or file loading.
"""
import argparse
import json

PREDICATE = """status='published'
    AND state_json::jsonb->>'supplement_revision' IS NOT NULL
    AND error_code IS NOT NULL"""


def cleanup(conn, *, apply=False):
    if apply:
        return conn.execute('UPDATE encounter_fact_generations SET error_code=NULL WHERE '+PREDICATE).rowcount
    return conn.execute('SELECT count(*) FROM encounter_fact_generations WHERE '+PREDICATE).fetchone()[0]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true',help='Clear matching error_code values; default counts only')
    args=parser.parse_args()
    try:
        import psycopg
        with psycopg.connect(host='/tmp',dbname='pharmacy_review',user='postgres',connect_timeout=3) as conn:
            if not args.apply:conn.execute('SET TRANSACTION READ ONLY')
            conn.execute("SET LOCAL statement_timeout='5s'")
            count=cleanup(conn,apply=args.apply)
        print(json.dumps({'cleared_generations' if args.apply else 'matching_generations':count}))
    except Exception as exc:
        # Never expose connection diagnostics or SQL parameter values.
        print(json.dumps({'error_type':type(exc).__name__}))
        return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
