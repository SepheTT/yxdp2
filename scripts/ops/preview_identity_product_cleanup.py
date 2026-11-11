#!/usr/bin/env python3
"""Read-only product-field diff. No model, reingest, refresh, confirmation or writes.

Run from the repository root with backend/.venv/bin/python -B. Uses the normal
local PG configuration, or a DSN supplied through --dsn-env (never printed).
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

import psycopg
from psycopg.rows import dict_row
from app.services.document_identity_extractor import EXTRACTOR_VERSION, PRODUCT_FIELDS, generate_candidate

# User-protected documents: this script only reads their current projection.
NEVER_REINGEST_REFRESH = ('879a5c27-', '3fb79318-')


def has_manual_basis(value):
    if isinstance(value, dict):
        return 'manual_basis' in value or any(has_manual_basis(child) for child in value.values())
    return isinstance(value, list) and any(has_manual_basis(child) for child in value)


def preview(conn):
    # Fail closed if a caller forgets the read-only transaction used by main().
    if conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] != 'on':
        raise ValueError('READ_ONLY_TRANSACTION_REQUIRED')
    rows = conn.execute('''SELECT d.doc_id,d.identity_card_state,d.identity_confirmed_by,
        d.identity_confirmed_at,d.identity_card_json,d.identity_card_draft_json,
        EXISTS (SELECT 1 FROM kb_document_identity_events e WHERE e.doc_id=d.doc_id
                AND e.action='edit') AS has_edit_event
        FROM kb_documents d WHERE d.doc_type='drug_label'
          OR d.identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label'
        ORDER BY d.doc_id''').fetchall()
    changes, formal_needs_review, skipped, failures = [], [], [], []
    fields, comparison_counts = Counter(), Counter()
    for row in rows:
        doc_id = row['doc_id']
        draft, card = row['identity_card_draft_json'], row['identity_card_json']
        if (row['identity_card_state'] == 'confirmed' or row['identity_confirmed_by']
                or row['identity_confirmed_at']):
            skipped.append(dict(doc_id=doc_id, reason='confirmed_or_formal_card_protected'))
            continue
        if row['has_edit_event'] or has_manual_basis(draft) or has_manual_basis(card):
            skipped.append(dict(doc_id=doc_id, reason='manual_edit_protected'))
            continue
        comparison_kind = 'formal_needs_review' if card and row['identity_card_state'] == 'needs_review' else 'draft'
        if card and comparison_kind != 'formal_needs_review':
            skipped.append(dict(doc_id=doc_id, reason='confirmed_or_formal_card_protected'))
            continue
        current = draft or card
        if not current:
            skipped.append(dict(doc_id=doc_id, reason='no_identity_card'))
            continue
        try:
            candidate = generate_candidate(conn, doc_id)
        except Exception as exc:
            # Exception messages may contain SQL/source text; emit the type only.
            failures.append(dict(doc_id=doc_id, error_type=type(exc).__name__))
            continue
        if 'canonical_source_unavailable' in candidate['issues'] or not candidate.get('provenance'):
            skipped.append(dict(doc_id=doc_id, reason='canonical_source_unavailable'))
            continue
        comparison_counts[comparison_kind] += 1
        old, new = current.get('product') or {}, candidate['product']
        diff = [dict(field=field, old=old.get(field), new=new.get(field))
                for field in PRODUCT_FIELDS if old.get(field) != new.get(field)]
        if diff:
            protected = any(doc_id.startswith(prefix) for prefix in NEVER_REINGEST_REFRESH)
            change = dict(doc_id=doc_id, comparison_kind=comparison_kind,
                compared_card='draft' if draft else 'formal', never_reingest_refresh=protected, fields=diff)
            changes.append(change)
            if comparison_kind == 'formal_needs_review':
                formal_needs_review.append(change)
            fields.update(change['field'] for change in diff)
    return dict(read_only=True, database_writes=0, model_calls=0, extractor_version=EXTRACTOR_VERSION,
        scanned_documents=len(rows), changed_documents=len(changes), changed_fields=dict(fields),
        compared_documents=sum(comparison_counts.values()), comparison_counts=dict(comparison_counts),
        documents=changes, formal_needs_review=formal_needs_review, skipped=skipped, failures=failures,
        never_reingest_refresh=[dict(doc_id=row['doc_id'], present=True) for row in rows
            if any(row['doc_id'].startswith(prefix) for prefix in NEVER_REINGEST_REFRESH)] +
            [dict(doc_id_prefix=prefix, present=False) for prefix in NEVER_REINGEST_REFRESH
             if not any(row['doc_id'].startswith(prefix) for row in rows)])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn-env', help='environment variable containing the DSN; no DSN is printed')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.dsn_env:
        dsn = os.environ.get(args.dsn_env)
        if not dsn:
            parser.error('DSN_ENV_REQUIRED')
    else:
        from app.core.config import get_settings
        dsn = get_settings().pg_dsn
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.transaction():
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        result = preview(conn)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({key: result[key] for key in ('read_only', 'database_writes', 'model_calls',
        'scanned_documents', 'compared_documents', 'comparison_counts', 'changed_documents', 'changed_fields')}, ensure_ascii=False))
    return 1 if result['failures'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
