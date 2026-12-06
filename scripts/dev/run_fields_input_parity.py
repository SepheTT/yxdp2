"""Offline, read-only: the model input text of every published version is byte-identical
before and after the run-time questions change (services/run_fields.py).

For each published version it builds one input set from the version's own input_schema
(every non-resource field filled, then every field empty), renders the text exactly as the two
encounter run entries rendered it before the change and as they render it now, and compares bytes.
No model call, no write. Usage (repository root):

    PYTHONPATH=backend backend/.venv/bin/python scripts/dev/run_fields_input_parity.py [--dsn DSN]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg
from psycopg.rows import dict_row

from app.services import run_fields as asked
from app.services.skill_run_service import _build_input_text

DEFAULT = "分析本次绑定的一次就诊。"


def old_trial(version, inputs, encounter):
    text = _build_input_text(version, inputs)
    return DEFAULT if encounter and not text.strip() else text


def new_trial(version, inputs, encounter):
    inputs, block, _ = asked.split_inputs(version, inputs)
    text = _build_input_text(version, inputs)
    if encounter and not text.strip():
        text = DEFAULT
    return asked.with_block(text, block)


def old_formal(version, inputs):
    return _build_input_text(version, inputs) or DEFAULT


def new_formal(version, inputs):
    inputs, block, _ = asked.split_inputs(version, inputs)
    return asked.with_block(_build_input_text(version, inputs) or DEFAULT, block)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dsn', default=os.getenv('PG_DSN', 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review'))
    args = parser.parse_args()
    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.read_only = True
        rows = conn.execute('''SELECT skill_version_id, logic_notes, input_schema_json FROM skill_versions
                               WHERE is_published = 1 ORDER BY skill_version_id''').fetchall()
    checked = differences = marked = 0
    for row in rows:
        schema = row['input_schema_json']
        schema = json.loads(schema) if isinstance(schema, str) else (schema or {})
        version = dict(logic_notes=row['logic_notes'], input_schema=schema)
        marked += bool(asked.asked_fields(version))
        fields = [f for f in (schema.get('fields') or []) if isinstance(f, dict) and f.get('key')]
        encounter = any(f.get('type') in ('encounter', 'list<encounter>') for f in fields)
        text_keys = [f['key'] for f in fields if f.get('type') not in ('encounter', 'list<encounter>', 'file', 'list<file>')]
        for inputs in ({key: f'样例{index}' for index, key in enumerate(text_keys)}, {key: '' for key in text_keys}):
            checked += 1
            pairs = ((old_trial(version, dict(inputs), encounter), new_trial(version, dict(inputs), encounter)),
                     (old_formal(version, dict(inputs)), new_formal(version, dict(inputs))))
            if any(a.encode('utf-8') != b.encode('utf-8') for a, b in pairs):
                differences += 1
                print('DIFF', row['skill_version_id'])
    print(json.dumps(dict(published_versions=len(rows), input_sets=checked, versions_with_questions=marked,
                          byte_differences=differences), ensure_ascii=False))
    return 1 if differences else 0


if __name__ == '__main__':
    sys.exit(main())
