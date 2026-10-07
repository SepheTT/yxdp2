#!/usr/bin/env python3
"""Offline table result recheck. Reads JSON/JSON.gz; never connects to a DB.

Input: {run_id, items:[{item_index,status,frozen_input_json,result_json,
child_output,child_status}]}. JSON fields may be objects or persisted strings.
Child source_refs must be the host-captured receipt ledger, not model citations.
The offline file is trusted export evidence; this script cannot authenticate
receipt HMACs without the live host secret and does not read that secret.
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


def replay(data, *, result_format=None):
    from app.services.user_table_review import extract_child_result, DEFAULT_RESULT_FORMAT
    before, after, transitions = Counter(), Counter(), Counter()
    items = []
    for row in data['items']:
        if row['status'] != 'success':
            before[row['status']] += 1
            after[row['status']] += 1
            items.append(dict(item_index=row['item_index'], status=row['status'], recalculated=False))
            continue
        saved = decoded(row['result_json'])
        child = dict(saved['child_run'])
        text = row.get('child_output', child.get('output_text', saved['result'].get('child_output')))
        if text is None:
            raise ValueError(f"item {row['item_index']}: child output missing")
        child['status'] = row.get('child_status', child['status'])
        if any(s.get('origin_run_id') != child['run_id'] for s in child.get('source_refs', [])):
            raise ValueError(f"item {row['item_index']}: foreign child source receipt")
        result = extract_child_result(decoded(row['frozen_input_json']), text, child,
                                      result_format or DEFAULT_RESULT_FORMAT)
        old, new = saved['result']['verdict'], result['verdict']
        before[old] += 1
        after[new] += 1
        transitions[old + ' → ' + new] += 1
        items.append(dict(item_index=row['item_index'], child_run_id=child['run_id'],
                          before=old, after=new, extracted_conclusion=result['extracted_conclusion'],
                          findings=result['findings'], recalculated=True))
    return dict(run_id=data.get('run_id'), mode='offline_no_db_writes', total=len(items),
                before=dict(before), after=dict(after), transitions=dict(transitions), items=items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, help='Write detailed JSON to a local file')
    parser.add_argument('--result-format', type=Path, help='Optional custom conclusion_label/verdict_map JSON')
    args = parser.parse_args()
    # Offline replay never loads .env or permits a real model route.
    os.environ['YXDP2_TEST_MODE'] = '1'
    os.environ['LLM_MOCK_MODE'] = 'true'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
    raw = args.input.read_bytes()
    data = json.loads(gzip.decompress(raw) if args.input.suffix == '.gz' else raw)
    fmt = json.loads(args.result_format.read_text()) if args.result_format else None
    result = replay(data, result_format=fmt)
    if args.output:
        if args.output.resolve() == args.input.resolve():
            parser.error('output must not overwrite the input evidence')
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k:v for k,v in result.items() if k != 'items'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
