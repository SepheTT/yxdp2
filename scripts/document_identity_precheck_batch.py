#!/usr/bin/env python3
"""Submit Claude prechecks through authenticated admin API; default is a dry run.

Input: {"reviewer_kind":"claude_delegate","items":[{"file_id":...,"expected_revision":...,
"operation_id":...,"reason":...,"patch":...,"uncertainties":[...]}]}.
Never reads .env, never connects to PostgreSQL, never confirms.
"""
import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, required=True)
    p.add_argument('--base-url', default='http://127.0.0.1:8000/api/v1')
    p.add_argument('--execute', action='store_true')
    args = p.parse_args()
    payload = json.loads(args.input.read_text())
    if set(payload) - {'reviewer_kind','items'} or payload.get('reviewer_kind') != 'claude_delegate':
        p.error('reviewer_kind must be claude_delegate; no other actions supported')
    items = payload.get('items', [])
    if not 1 <= len(items) <= 49 or len({('file',i.get('file_id')) if i.get('file_id') else ('doc',i.get('doc_id')) for i in items}) != len(items):
        p.error('require 1..49 distinct files')
    allowed = {'file_id','doc_id','expected_revision','operation_id','reason','patch','uncertainties'}
    for item in items:
        if set(item)-allowed or not {'expected_revision','operation_id','reason','uncertainties'} <= set(item) or bool(item.get('file_id')) == bool(item.get('doc_id')):
            p.error('invalid precheck item')
    if not args.execute:
        print(f'DRY RUN: {len(items)} Claude prechecks; 0 writes; 0 confirmations')
        return
    token = os.environ.get('DOCCARD_ADMIN_TOKEN')
    if not token:
        p.error('DOCCARD_ADMIN_TOKEN required for --execute')
    request = Request(args.base_url.rstrip('/')+'/library/identity/precheck-batch',
        data=json.dumps(payload,ensure_ascii=False).encode(),method='POST',
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urlopen(request, timeout=120) as response:
        result = json.load(response)
    if not result.get('success'):
        raise RuntimeError('PRECHECK_BATCH_REJECTED')
    print(f"{len(result['data']['documents'])} prechecks persisted; 0 confirmations")


if __name__ == '__main__':
    main()
