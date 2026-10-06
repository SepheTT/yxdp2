#!/usr/bin/env python3
"""Read-only identity preview. Explicit DSN; never loads .env or persists/confirms."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services.document_identity_extractor import generate_candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True)
    parser.add_argument('--expected-count', type=int, default=49)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows = conn.execute('SELECT doc_id,doc_title,doc_type FROM kb_documents ORDER BY doc_id').fetchall()
        if len(rows) != args.expected_count:
            parser.error(f'inventory changed: expected {args.expected_count}, found {len(rows)}; verify inventory before retry')
        cards = [dict(**row, candidate=generate_candidate(conn, row['doc_id'])) for row in rows]
        conn.rollback()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(read_only=True, confirmed=0, total=len(cards), documents=cards), ensure_ascii=False, indent=2))
    print(f'{len(cards)} candidates; 0 database writes; 0 confirmations -> {args.output}')


if __name__ == '__main__':
    main()
