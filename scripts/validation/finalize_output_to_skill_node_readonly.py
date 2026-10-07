"""Read persisted child/table output parity; no app config, model calls or writes.

This checks delivery and conflicting conclusion lines, not clinical correctness
or receipt signatures. It never loads .env or emits clinical answer bodies.
"""
from __future__ import annotations

import argparse
import json
import re

import psycopg
from psycopg.rows import dict_row


PARENT = '2ea11e99-73d0-4646-af61-7f6a948a2562'
CHILDREN = (
    'b7cddc05-f4e1-4887-a9a8-3d8939d41bfb',
    '2d9884f5-b108-48c8-9046-0460d294b197',
    '474e24ed-6f5a-471c-acc2-b83793b4c891',
    '8b806cfe-ac25-47de-b2be-51d53ee1a276',
)


def decoded(value, default):
    return json.loads(value) if isinstance(value, str) else value if value is not None else default


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', default='postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review')
    args = parser.parse_args()
    with psycopg.connect(args.dsn, autocommit=True, row_factory=dict_row,
                         options='-c default_transaction_read_only=on') as conn:
        conn.execute('SET default_transaction_read_only=on')
        with conn.transaction():
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            rows = conn.execute('''SELECT run_id,status,parent_run_id,output,output_object_json,
                warnings_json,trace_json FROM general_runs WHERE run_id=ANY(%s)''', (list(CHILDREN),)).fetchall()
            items = conn.execute('''SELECT item_index,result_json FROM workflow_v2_iteration_items
                WHERE parent_run_id=%s ORDER BY item_index''', (PARENT,)).fetchall()
    by_child = {}
    for item in items:
        payload = decoded(item['result_json'], {})
        child_id = (payload.get('child_run') or {}).get('run_id')
        by_child[child_id] = (item['item_index'], payload.get('result') or {})
    summaries = []
    for row in rows:
        index, table = by_child.get(row['run_id'], (None, {}))
        output = row['output'] or ''
        clean = re.sub(r'\*\*|__|`', '', output)
        values = re.findall(r'^\s*(?:#{1,6}\s*)?总体结论\s*[:：]\s*(.*?)\s*$', clean, re.M)
        agent = decoded(row['trace_json'], {}).get('agent_trace') or {}
        summaries.append(dict(
            run_id=row['run_id'], sequence=index + 1 if index is not None else None,
            status=row['status'], parent_matches=row['parent_run_id'] == PARENT,
            output_chars=len(output), table_received_same_output=table.get('child_output') == output,
            conclusion_values=values, conflicting_conclusions=len(set(values)) > 1,
            table_conclusion_values=table.get('extracted_conclusion'), table_verdict=table.get('verdict'),
            finding_gap_reasons=sorted({g for f in table.get('findings', []) for g in f.get('gap_reasons', [])}),
            output_object_present=row['output_object_json'] is not None,
            evidence_floor_present=bool(agent.get('evidence_floor')),
            adopted_source_count=len((decoded(row['trace_json'], {}).get('knowledge_grounding') or {}).get('sources', [])),
            served_source_count=len((agent.get('knowledge_grounding_audit') or {}).get('served_sources', [])),
            warnings=decoded(row['warnings_json'], []),
        ))
    summaries.sort(key=lambda item: item['sequence'] or 0)
    complete = (len(rows) == len(CHILDREN) and all(s['parent_matches'] and s['table_received_same_output']
                                                for s in summaries))
    print(json.dumps({'read_only':True, 'all_four_outputs_delivered':complete,
                      'receipt_signatures_checked':False, 'runs':summaries}, ensure_ascii=False, indent=2))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
