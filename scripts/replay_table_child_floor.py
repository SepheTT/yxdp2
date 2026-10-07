#!/usr/bin/env python3
"""Read-only child-floor replay. No models, writes to DB, .env or host secrets.

Use --dsn/--run-id to export the persisted inputs/children in a read-only
transaction, or --snapshot for a trusted offline JSON(.gz) export. Historical
children reuse the parent's already captured receipt ledger; offline replay
cannot authenticate HMACs and does not pretend to do so.
"""
import argparse
from collections import Counter
import gzip
import json
import os
from pathlib import Path
import sys


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def export_snapshot(dsn, run_id):
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        conn.execute('SET default_transaction_read_only=on')
        with conn.transaction():
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            parent = conn.execute('SELECT run_id,inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            if not parent:
                raise ValueError('parent run not found')
            rows = conn.execute('''SELECT item_index,item_key,status,frozen_input_json,result_json
                FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index''', (run_id,)).fetchall()
            for row in rows:
                saved = decoded(row['result_json'] or '{}')
                child_id = (saved.get('child_run') or {}).get('run_id')
                row['child'] = conn.execute('''SELECT run_id,parent_run_id,skill_id,skill_version_id,status,
                    trace_json,output AS output_text FROM general_runs WHERE run_id=%s''', (child_id,)).fetchone() if child_id else None
    return dict(parent=parent, items=rows)


def replay(data, *, result_format=None):
    from app.services.user_table_review import extract_child_result, DEFAULT_RESULT_FORMAT
    parent = data['parent']
    frozen = decoded(parent['inputs_json'])['_table_review']['skills']['judge']
    before, after, transitions, rejected = Counter(), Counter(), Counter(), Counter()
    items = []
    for row in data['items']:
        saved = decoded(row['result_json'] or '{}')
        old = saved.get('result', {}).get('verdict', row['status'])
        before[old] += 1
        if row['status'] != 'success':
            after[old] += 1
            items.append(dict(item_index=row['item_index'], before=old, after=old, recalculated=False))
            continue
        child_row = row['child']
        captured = saved['child_run']
        if (not child_row or child_row['run_id'] != captured['run_id']
                or child_row['parent_run_id'] != parent['run_id']
                or any(child_row[k] != frozen[k] for k in ('skill_id', 'skill_version_id'))):
            raise ValueError('child identity/version mismatch')
        agent = (decoded(child_row['trace_json']) or {}).get('agent_trace') or {}
        child = dict(captured, status=child_row['status'])
        if 'evidence_floor' in agent:
            child['evidence_floor'] = agent['evidence_floor']
        result = extract_child_result(decoded(row['frozen_input_json']), child_row['output_text'], child,
                                      result_format or DEFAULT_RESULT_FORMAT)
        new = result['verdict']
        after[new] += 1
        transitions[old + ' → ' + new] += 1
        rejected.update(c.get('reason') for f in saved['result']['findings'] for c in f.get('rejected_citations', []))
        items.append(dict(item_index=row['item_index'], child_run_id=child_row['run_id'], before=old, after=new,
                          authority=result.get('evidence_authority', 'legacy'), findings=result['findings'], recalculated=True))
    return dict(run_id=parent['run_id'], mode='read_only_child_floor_replay', total=len(items),
                before=dict(before), after=dict(after), transitions=dict(transitions),
                prior_rejected_citations=dict(rejected), items=items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--dsn', help='Explicit DSN; connection is forced read-only')
    source.add_argument('--snapshot', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--export', type=Path, help='Write trusted input snapshot JSON(.gz)')
    parser.add_argument('--output', type=Path, help='Write detailed replay JSON')
    parser.add_argument('--result-format', type=Path)
    args = parser.parse_args()
    if args.dsn and not args.run_id: parser.error('--dsn requires --run-id')
    paths = [p.resolve() for p in (args.snapshot, args.export, args.output) if p]
    if len(paths) != len(set(paths)): parser.error('input/export/output paths must be distinct')
    os.environ['YXDP2_TEST_MODE'] = '1'
    os.environ['LLM_MOCK_MODE'] = 'true'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
    if args.dsn:
        data = export_snapshot(args.dsn, args.run_id)
    else:
        raw = args.snapshot.read_bytes()
        data = json.loads(gzip.decompress(raw) if args.snapshot.suffix == '.gz' else raw)
    result = replay(data, result_format=json.loads(args.result_format.read_text()) if args.result_format else None)
    if args.export:
        raw = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
        args.export.write_bytes(gzip.compress(raw, mtime=0) if args.export.suffix == '.gz' else raw)
    if args.output: args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'items'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
