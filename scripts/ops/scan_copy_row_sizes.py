#!/usr/bin/env python3
"""Find rows that may exceed PostgreSQL's text COPY buffer without reading payloads.

Run with the backup database role and the application's normal PG_DSN. Only
table names, run IDs, snapshot-local CTIDs and sizes leave PostgreSQL. A result
without findings does not certify native JSONB or other estimated data types.
"""

import argparse
import json
import os
from pathlib import Path
import sys

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


COPY_LIMIT_BYTES = 1 << 30
TEXT_TYPES = {'text', 'varchar', 'bpchar'}
JSON_TYPES = {'json', 'jsonb'}
TABLE_COLUMNS = """
SELECT c.relname AS table_name, a.attname AS column_name, t.typname AS type_name
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
WHERE n.nspname = %s AND c.relkind = 'r' AND c.relpersistence <> 't'
  AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
ORDER BY c.relname, a.attnum
"""


def tables(conn, schema, requested):
    columns = {}
    for row in conn.execute(TABLE_COLUMNS, (schema,)):
        columns.setdefault(row['table_name'], {})[row['column_name']] = row['type_name']
    if requested:
        missing = sorted(set(requested) - columns.keys())
        if missing:
            raise ValueError('table_missing')
        return {name: columns[name] for name in dict.fromkeys(requested)}
    return {name: types for name, types in columns.items() if name == 'general_runs' or any(
        typ in JSON_TYPES or column.endswith('_json') and typ in TEXT_TYPES
        for column, typ in types.items())}


def candidate_query(schema, table, columns, json_expansion):
    """TEXT uses the uncompressed TOAST length. Other types remain estimates."""
    stored, text, estimated = [], [], []
    for name, kind in columns.items():
        column = sql.Identifier(name)
        size = sql.SQL('coalesce(pg_catalog.pg_column_size({})::bigint,0)').format(column)
        stored.append(size)
        if kind in TEXT_TYPES:
            text.append(sql.SQL('coalesce(pg_catalog.octet_length({})::bigint,0)').format(column))
        else:
            # Covers ordinary scalar formatting and text COPY escaping. JSON
            # and TOASTable non-text types can expand more than this estimate.
            estimated.append(sql.SQL('greatest(64::bigint, {} * {})').format(
                size, sql.Literal(json_expansion)))

    def total(terms):
        return sql.SQL(' + ').join(terms) if terms else sql.SQL('0::bigint')

    run_id = sql.SQL(', run_id') if table == 'general_runs' and 'run_id' in columns else sql.SQL('')
    return sql.SQL('''
        WITH sizes AS (
            SELECT ctid::text AS row_location {run_id},
              ({stored}) AS stored_column_bytes,
              ({text}) AS raw_text_bytes,
              ({estimated}) AS other_copy_bytes_estimate
            FROM ONLY {table}
        )
        SELECT row_location {run_id}, stored_column_bytes, raw_text_bytes,
               other_copy_bytes_estimate, 2 * raw_text_bytes + other_copy_bytes_estimate + {overhead}
                 AS copy_bytes_estimate
        FROM sizes
        WHERE 2 * raw_text_bytes + other_copy_bytes_estimate + {overhead} >= %s
    ''').format(run_id=run_id, stored=total(stored), text=total(text),
        estimated=total(estimated), table=sql.Identifier(schema, table),
        overhead=sql.Literal(3 * len(columns) + 1))


def emit(record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


def scan(conn, *, schema, requested, threshold, json_expansion, timeout):
    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    conn.execute("SELECT pg_catalog.set_config('statement_timeout', %s, true)", (f'{timeout}s',))
    conn.execute('SET LOCAL row_security = off')
    server_encoding = conn.execute('SHOW server_encoding').fetchone()['server_encoding']
    if server_encoding != 'UTF8' or conn.info.encoding != 'utf-8':
        raise ValueError('utf8_copy_required')
    schema = schema or conn.execute('SELECT current_schema() AS name').fetchone()['name']
    selected = tables(conn, schema, requested)
    if not selected or (not requested and 'general_runs' not in selected):
        raise ValueError('no_general_runs_in_schema')
    findings = 0
    for name, columns in selected.items():
        query = candidate_query(schema, name, columns, json_expansion)
        with conn.cursor(name='copy_risk_rows') as cursor:
            cursor.execute(query, (threshold,))
            for row in cursor:
                findings += 1
                emit(dict(type='row', schema=schema, table=name,
                    text_alone_at_limit=row['raw_text_bytes'] >= COPY_LIMIT_BYTES, **row))
    estimated_tables = {name: sorted(set(columns.values()) - TEXT_TYPES)
        for name, columns in selected.items() if set(columns.values()) - TEXT_TYPES}
    emit(dict(type='summary', schema=schema, tables_scanned=len(selected), findings=findings,
        threshold_bytes=threshold, copy_buffer_limit_bytes=COPY_LIMIT_BYTES,
        estimated_tables=estimated_tables, estimate_can_undercount=bool(estimated_tables),
        non_text_expansion_estimate=json_expansion, text_copy_escape_upper_factor=2))
    return int(bool(findings))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schema', help='default: application connection current schema')
    parser.add_argument('--table', action='append', default=[], help='limit scan to this table, repeatable')
    parser.add_argument('--threshold-bytes', type=int, default=COPY_LIMIT_BYTES - (1 << 20))
    parser.add_argument('--json-expansion', type=int, default=16,
        help='estimate for native JSON/JSONB and other non-text types, including escaping')
    parser.add_argument('--timeout-seconds', type=int, default=120, help='PostgreSQL statement timeout')
    args = parser.parse_args(argv)
    if not (0 < args.threshold_bytes <= COPY_LIMIT_BYTES and 1 <= args.json_expansion <= 1000
            and 0 < args.timeout_seconds <= 86400):
        parser.error('invalid threshold, expansion or timeout')
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / 'backend'))
    try:
        from app.core.config import _load_env_file

        for env_file in (root / '.env', root / 'backend/.env'):
            _load_env_file(env_file)
        with psycopg.connect(os.environ.get('PG_DSN', ''), row_factory=dict_row, connect_timeout=10) as conn:
            return scan(conn, schema=args.schema, requested=args.table, threshold=args.threshold_bytes,
                json_expansion=args.json_expansion, timeout=args.timeout_seconds)
    except (psycopg.Error, ValueError, OSError) as exc:
        # Driver messages can include connection details or a value rejected by SQL.
        emit(dict(type='scan_error', error=type(exc).__name__, sqlstate=getattr(exc, 'sqlstate', None)))
        return 2


if __name__ == '__main__':
    sys.exit(main())
