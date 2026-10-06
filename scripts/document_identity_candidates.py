#!/usr/bin/env python3
"""Read-only identity preview. Explicit DSN; never loads .env or persists/confirms."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services.document_identity_migration_service import preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True)
    parser.add_argument('--expected-count', type=int, default=49)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        try:
            result = preview(conn, expected_count=args.expected_count)
        except ValueError as exc:
            parser.error(str(exc))
        conn.rollback()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"{result['total']} candidates; 0 database writes; 0 confirmations -> {args.output}")


if __name__ == '__main__':
    main()
