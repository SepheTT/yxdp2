#!/usr/bin/env python3
"""File-only, deterministic identity re-extraction. Caller supplies backend PYTHONPATH.

No models, services, uploads, source files, formal cards or settings are changed.
All artifacts are UTF-8 JSON, ASCII escaped, atomically replaced with mode 0600.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

import psycopg
from psycopg.rows import dict_row
from app.services.document_identity_extractor import EXTRACTOR_VERSION, digest, generate_candidate, load_document
from app.services.document_identity_service import mutate
from app.services.material_blocks.label_catalog import qualifies

SCHEMA = 'identity_reextract/v1'
# extract() at document_identity/v8 emits no clock/random fields. Hash the ENTIRE
# draft, including metadata; never silently ignore a future extractor field.
VOLATILE_FIELDS = ()
RECORD_FIELDS = {'extractor_version', 'extraction_key', 'issues'}
MUTABLE_COLUMNS = {'identity_card_draft_json', 'identity_card_revision'}


class GuardError(ValueError):
    """Only stable ASCII codes, never database exceptions or document content."""


def require(condition, code):
    if not condition:
        raise GuardError(code)


def now():
    return datetime.now(timezone.utc).isoformat()


def has_manual_basis(value):
    if isinstance(value, dict):
        return 'manual_basis' in value or any(has_manual_basis(v) for v in value.values())
    return isinstance(value, list) and any(has_manual_basis(v) for v in value)


def draft_hash(value):
    return digest(value)


def field_diffs(old, new, prefix=''):
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(set(old) | set(new)):
            path = prefix + '.' + key if prefix else key
            if key not in old or key not in new:
                out.append(dict(field=path, old=old.get(key), new=new.get(key),
                                old_present=key in old, new_present=key in new))
            else:
                out.extend(field_diffs(old[key], new[key], path))
        return out
    # Python equality conflates True, 1 and 1.0; the reviewed JSON must not.
    return [] if digest(old) == digest(new) else [dict(field=prefix, old=old, new=new)]


def source_file_backfill_allowed(old, new, source_file_id):
    left = old.get('source_snapshot') if isinstance(old, dict) else None
    right = new.get('source_snapshot') if isinstance(new, dict) else None
    return (isinstance(left, dict) and isinstance(right, dict) and bool(source_file_id)
        and left.get('source_file_id') is None and right.get('source_file_id') == source_file_id
        and digest({k: v for k, v in left.items() if k != 'source_file_id'})
        == digest({k: v for k, v in right.items() if k != 'source_file_id'}))


def forbidden_diffs(old, new, allowed_fields, source_file_id):
    allowed = set(allowed_fields) | RECORD_FIELDS
    backfill = source_file_backfill_allowed(old, new, source_file_id)
    def permits(path):
        if path.startswith('source_snapshot'):
            return path == 'source_snapshot.source_file_id' and backfill
        return (any(path == key or path.startswith(key + '.') for key in allowed)
            or any(path == 'provenance.' + key or path.startswith('provenance.' + key + '.')
                   for key in allowed_fields))
    return [d for d in field_diffs(old, new) if not permits(d['field'])]


def short(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))[:40]


def summarized(diffs):
    return [dict(field=d['field'], old=short(d['old']), new=short(d['new']),
                 **{k: d[k] for k in ('old_present', 'new_present') if k in d}) for d in diffs]


def read_json(path):
    with Path(path).open('r', encoding='utf-8') as handle:
        return json.load(handle)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(value, handle, ensure_ascii=True, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        parent_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def config_checked(value):
    require(isinstance(value, dict), 'CONFIG_OBJECT_REQUIRED')
    require(isinstance(value.get('doc_type'), str) and bool(value['doc_type']), 'DOC_TYPE_REQUIRED')
    require(all(isinstance(value.get(k), str) and value[k].strip() for k in ('reason', 'actor')),
            'REASON_ACTOR_REQUIRED')
    fields = value.get('allowed_fields')
    require(isinstance(fields, list) and all(isinstance(f, str) and
        re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*', f) and
        f.split('.')[0] not in {'source_snapshot', 'provenance', 'schema_version'} for f in fields),
        'INVALID_ALLOWED_FIELDS')
    for key in ('doc_ids', 'protected_doc_ids'):
        ids = value.get(key, [])
        require(isinstance(ids, list) and all(isinstance(i, str) and i for i in ids)
                and len(ids) == len(set(ids)), 'INVALID_DOC_IDS')
    return value


@contextmanager
def transaction(conn, *, readonly=False):
    with conn.transaction():
        if readonly:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            require(conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on',
                    'READ_ONLY_REQUIRED')
        conn.execute("SET LOCAL lock_timeout='5s'")
        yield


def database_id(conn):
    return dict(conn.execute('''SELECT current_database() AS name,
        (SELECT oid::text FROM pg_database WHERE datname=current_database()) AS database_oid,
        inet_server_addr()::text AS server_addr, inet_server_port() AS server_port''').fetchone())


def row_json(conn, doc_id):
    row = conn.execute('SELECT to_jsonb(d) AS data FROM kb_documents d WHERE doc_id=%s', (doc_id,)).fetchone()
    require(row is not None, 'DOCUMENT_MISSING')
    return row['data']


def protected_hash(row):
    return digest({k: v for k, v in row.items() if k not in MUTABLE_COLUMNS})


def document_inventory(conn):
    return {r['data']['doc_id']: dict(hash=digest(r['data']),
        protected_hash=protected_hash(r['data']),
        updated_at={k: v for k, v in r['data'].items() if k.endswith('_at')})
        for r in conn.execute('SELECT to_jsonb(d) AS data FROM kb_documents d ORDER BY doc_id')}


def event_inventory(conn):
    return {r['data']['event_id']: dict(hash=digest(r['data']), doc_id=r['data']['doc_id'],
        operation_id=r['data']['operation_id']) for r in conn.execute(
            'SELECT to_jsonb(e) AS data FROM kb_document_identity_events e ORDER BY event_id')}


def formal_counts(conn):
    return dict(conn.execute('''SELECT count(*) FILTER (WHERE identity_card_json IS NOT NULL) AS formal,
        count(*) FILTER (WHERE identity_card_state='confirmed') AS confirmed FROM kb_documents''').fetchone())


def guard_failures(conn, row, config):
    failures = []
    # JSONB 'null' and SQL NULL both decode to None in psycopg. The platform's
    # extract CASE uses IS NULL, so assert that exact SQL condition as well.
    flags = conn.execute('''SELECT identity_card_json IS NULL AS no_formal_card,
        EXISTS (SELECT 1 FROM kb_document_identity_events e
                WHERE e.doc_id=d.doc_id AND e.action='edit') AS has_edit,
        EXISTS (SELECT 1 FROM kb_document_identity_events e WHERE e.doc_id=d.doc_id
                AND e.action IN ('precheck','batch_doc_type','confirm')) AS has_review
        FROM kb_documents d WHERE doc_id=%s''', (row['doc_id'],)).fetchone()
    for condition, reason, field in (
        (bool(flags and flags['no_formal_card']), 'formal_card_present', 'identity_card_json'),
        (row.get('identity_card_state') == 'pending', 'state_not_pending', 'identity_card_state'),
        (not row.get('identity_confirmed_by') and not row.get('identity_confirmed_at'),
         'confirmation_metadata_present', 'identity_confirmed_at'),
        (isinstance(row.get('identity_card_draft_json'), dict), 'draft_missing', 'identity_card_draft_json'),
        (not has_manual_basis(row.get('identity_card_draft_json')), 'manual_basis_present', 'manual_basis'),
        (row.get('doc_type') == config['doc_type'], 'doc_type_mismatch', 'doc_type'),
        (row['doc_id'] not in config.get('protected_doc_ids', []), 'protected_document', 'doc_id'),
        (not config.get('doc_ids') or row['doc_id'] in config['doc_ids'], 'outside_doc_ids', 'doc_id')):
        if not condition:
            failures.append(dict(reason=reason, field=field, value=short(row.get(field))))
    if flags and flags['has_edit']:
        failures.append(dict(reason='edit_event_present', field='events.action', value='edit'))
    if (flags and flags.get('has_review')) or (row.get('identity_card_draft_json') or {}).get('precheck'):
        failures.append(dict(reason='review_present', field='events.action', value='precheck/batch_doc_type/confirm'))
    result = qualifies(row, conn)
    if result != 'label_unconfirmed':
        failures.append(dict(reason='qualification_mismatch', field='qualifies', value=short(result)))
    return failures


def candidate_checked(conn, row, config):
    failures = guard_failures(conn, row, config)
    if failures:
        return None, failures
    new = generate_candidate(conn, row['doc_id'])
    old = row['identity_card_draft_json']
    forbidden = forbidden_diffs(old, new, config['allowed_fields'], row.get('source_file_id'))
    if forbidden:
        return None, [dict(reason='forbidden_difference', **d) for d in summarized(forbidden)]
    if draft_hash(old) == draft_hash(new):
        return None, [dict(reason='unchanged', field='draft', value='identical')]
    # mutate may reuse historical metadata or silently no-op. Exclude both cases
    # when they cannot produce exactly the reviewed candidate and one new event.
    history = conn.execute("""SELECT payload_json FROM kb_document_identity_events
        WHERE doc_id=%s AND action='extract' AND payload_json->>'extraction_key'=%s""",
        (row['doc_id'], new.get('extraction_key'))).fetchall()
    if history and (old.get('extraction_key') == new.get('extraction_key') or
                   any(draft_hash(h['payload_json'].get('metadata')) != draft_hash(new) for h in history)):
        return None, [dict(reason='extraction_history_conflict', field='extraction_key',
                           value=short(new.get('extraction_key')))]
    return new, []


def make_plan(conn, config):
    config = config_checked(config)
    with transaction(conn, readonly=True):
        docs, events = document_inventory(conn), event_inventory(conn)
        out = dict(schema=SCHEMA, kind='plan', run_id=str(uuid.uuid4()), created_at=now(),
            database=database_id(conn), config=config, extractor_version=EXTRACTOR_VERSION,
            volatile_fields=list(VOLATILE_FIELDS), read_only=True, transaction_read_only='on',
            documents=docs, formal_counts=formal_counts(conn), identity_event_count=len(events),
            identity_events=events, candidates=[], excluded=[])
        ids = config.get('doc_ids') or list(docs)
        for doc_id in ids:
            if doc_id not in docs:
                out['excluded'].append(dict(doc_id=doc_id, reasons=[dict(reason='document_missing', field='doc_id', value=short(doc_id))]))
                continue
            row = load_document(conn, doc_id)
            try:
                new, failures = candidate_checked(conn, row, config)
            except Exception as exc:
                # Database errors abort the transaction; do not continue it.
                if isinstance(exc, psycopg.Error):
                    raise
                new, failures = None, [dict(reason='extraction_failed', field='draft', value=type(exc).__name__[:40])]
            if failures:
                out['excluded'].append(dict(doc_id=doc_id, reasons=failures))
                continue
            out['candidates'].append(dict(doc_id=doc_id, old_revision=row['identity_card_revision'],
                old_state=row['identity_card_state'], old_draft_hash=draft_hash(row['identity_card_draft_json']),
                new_draft_hash=draft_hash(new), old_row_hash=docs[doc_id]['hash'],
                protected_hash=docs[doc_id]['protected_hash'], old_qualifies=qualifies(row, conn),
                differences=summarized(field_diffs(row['identity_card_draft_json'], new))))
        require(docs == document_inventory(conn) and events == event_inventory(conn), 'PLAN_CHANGED_DATA')
        return out


def load_plan(conn, path):
    plan = read_json(path)
    require(plan.get('schema') == SCHEMA and plan.get('kind') == 'plan', 'INVALID_PLAN')
    config_checked(plan['config'])
    require(plan['database'] == database_id(conn), 'DATABASE_MISMATCH')
    require(plan['extractor_version'] == EXTRACTOR_VERSION and plan['volatile_fields'] == list(VOLATILE_FIELDS),
            'EXTRACTOR_CHANGED')
    uuid.UUID(plan['run_id'])
    ids = [c['doc_id'] for c in plan['candidates']]
    require(len(ids) == len(set(ids)), 'DUPLICATE_CANDIDATE')
    return plan


def backup_plan(conn, plan_path, backup_path):
    readback_path = str(backup_path) + '.readback.json'
    require(not Path(backup_path).exists() and not Path(readback_path).exists(), 'BACKUP_ALREADY_EXISTS')
    with transaction(conn, readonly=True):
        plan = load_plan(conn, plan_path)
        backup = dict(schema=SCHEMA, kind='backup', run_id=plan['run_id'], database=plan['database'],
                      plan_sha256=file_sha256(plan_path), created_at=now(), documents=[])
        for c in plan['candidates']:
            raw = row_json(conn, c['doc_id'])
            require(digest(raw) == c['old_row_hash'] and raw['identity_card_revision'] == c['old_revision']
                    and draft_hash(raw['identity_card_draft_json']) == c['old_draft_hash'], 'BACKUP_PLAN_STALE')
            backup['documents'].append(dict(doc_id=c['doc_id'], old_draft=raw['identity_card_draft_json'],
                old_revision=raw['identity_card_revision'], old_state=raw['identity_card_state'],
                old_row_hash=digest(raw), protected_hash=protected_hash(raw)))
        write_json(backup_path, backup)
        reread = read_json(backup_path)
        require(reread == backup and len(reread['documents']) == len(plan['candidates']), 'BACKUP_READBACK_FAILED')
        checked = []
        for b in reread['documents']:
            raw = row_json(conn, b['doc_id'])
            require(digest(raw) == b['old_row_hash'] and raw['identity_card_draft_json'] == b['old_draft']
                and raw['identity_card_revision'] == b['old_revision'] and raw['identity_card_state'] == b['old_state'],
                'BACKUP_DATABASE_MISMATCH')
            checked.append(dict(doc_id=b['doc_id'], row_hash=digest(raw), draft_hash=draft_hash(b['old_draft'])))
        receipt = dict(schema=SCHEMA, kind='backup_readback', run_id=plan['run_id'], database=plan['database'],
            plan_sha256=file_sha256(plan_path), backup_sha256=file_sha256(backup_path), verified=True,
            transaction_read_only='on', verified_at=now(), count=len(checked), documents=checked)
        write_json(readback_path, receipt)
        return receipt


def load_bundle(conn, plan_path, backup_path):
    plan = load_plan(conn, plan_path)
    backup, receipt = read_json(backup_path), read_json(str(backup_path) + '.readback.json')
    psha, bsha = file_sha256(plan_path), file_sha256(backup_path)
    require(backup.get('schema') == SCHEMA and backup.get('kind') == 'backup'
        and receipt.get('schema') == SCHEMA and receipt.get('kind') == 'backup_readback'
        and receipt.get('verified') is True and receipt.get('transaction_read_only') == 'on'
        and backup.get('run_id') == receipt.get('run_id') == plan['run_id']
        and backup.get('database') == receipt.get('database') == plan['database']
        and backup.get('plan_sha256') == receipt.get('plan_sha256') == psha
        and receipt.get('backup_sha256') == bsha, 'BACKUP_BINDING_FAILED')
    docs = backup['documents']
    require(len(docs) == len(plan['candidates']) == receipt['count'] == len(receipt['documents']), 'BACKUP_COUNT_MISMATCH')
    by_id = {b['doc_id']: b for b in docs}
    require(len(by_id) == len(docs), 'BACKUP_DUPLICATE')
    checked = {r['doc_id']: r for r in receipt['documents']}
    require(len(checked) == len(docs), 'READBACK_DUPLICATE')
    for c in plan['candidates']:
        b, r = by_id.get(c['doc_id'], {}), checked.get(c['doc_id'], {})
        require(b.get('old_revision') == c['old_revision'] and b.get('old_state') == c['old_state']
            and b.get('old_row_hash') == r.get('row_hash') == c['old_row_hash']
            and b.get('protected_hash') == c['protected_hash']
            and draft_hash(b.get('old_draft')) == r.get('draft_hash') == c['old_draft_hash'], 'BACKUP_CONTENT_MISMATCH')
    return plan, by_id, dict(plan_sha256=psha, backup_sha256=bsha,
                            backup_readback_sha256=file_sha256(str(backup_path) + '.readback.json'))


def operation_id(plan, c):
    return str(uuid.uuid5(uuid.UUID(plan['run_id']), c['doc_id']))


def get_operation(conn, op):
    return conn.execute('SELECT * FROM kb_document_identity_events WHERE operation_id=%s', (op,)).fetchone()


def check_operation(event, plan, c):
    require(event and event['doc_id'] == c['doc_id'] and event['operation_id'] == operation_id(plan, c)
        and event['actor'] == plan['config']['actor'] and event['reason'] == plan['config']['reason']
        and event['action'] in {'extract', 'extract_reuse'}
        and event['before_revision'] == c['old_revision'] and event['after_revision'] == c['old_revision'] + 1
        and event['before_hash'] == c['old_draft_hash'] and event['after_hash'] == c['new_draft_hash']
        and draft_hash(event['payload_json'].get('metadata')) == c['new_draft_hash'], 'OPERATION_EVIDENCE_MISMATCH')


def check_written(conn, plan, c):
    row = load_document(conn, c['doc_id'])
    raw = row_json(conn, c['doc_id'])
    require(draft_hash(row['identity_card_draft_json']) == c['new_draft_hash'], 'POST_DRAFT_MISMATCH')
    no_formal_card = conn.execute('SELECT identity_card_json IS NULL AS value FROM kb_documents WHERE doc_id=%s',
                                 (c['doc_id'],)).fetchone()['value']
    require(row['identity_card_state'] == 'pending' and no_formal_card, 'POST_STATE_MISMATCH')
    require(row['identity_card_revision'] == c['old_revision'] + 1, 'POST_REVISION_MISMATCH')
    require(protected_hash(raw) == c['protected_hash'], 'POST_OTHER_COLUMNS_CHANGED')
    require(qualifies(row, conn) == c['old_qualifies'] == 'label_unconfirmed', 'POST_QUALIFICATION_CHANGED')
    event = get_operation(conn, operation_id(plan, c))
    check_operation(event, plan, c)
    return dict(doc_id=c['doc_id'], operation_id=operation_id(plan, c), event_id=event['event_id'],
                new_revision=row['identity_card_revision'], new_draft_hash=c['new_draft_hash'],
                new_row_hash=digest(raw))


def receipt_checked(receipt, plan, binding):
    require(receipt.get('schema') == SCHEMA and receipt.get('kind') == 'write_receipt'
        and receipt.get('run_id') == plan['run_id'] and receipt.get('database') == plan['database']
        and all(receipt.get(k) == v for k, v in binding.items()), 'WRITE_RECEIPT_BINDING_FAILED')
    completed = receipt.get('completed', [])
    ids = {c['doc_id'] for c in plan['candidates']}
    require(isinstance(completed, list) and len(completed) == len({r['doc_id'] for r in completed})
        and all(r['doc_id'] in ids for r in completed), 'INVALID_WRITE_RECEIPT')
    return receipt


def check_output_path(output, inputs, backup=None):
    paths = [Path(p).resolve() for p in inputs if p]
    if backup:
        paths.append(Path(str(backup) + '.readback.json').resolve())
    require(Path(output).resolve() not in paths, 'OUTPUT_OVERLAPS_INPUT')


def write_plan(conn, plan_path, backup_path, output):
    plan, backups, binding = load_bundle(conn, plan_path, backup_path)
    receipt = (receipt_checked(read_json(output), plan, binding) if Path(output).exists() else
        dict(schema=SCHEMA, kind='write_receipt', run_id=plan['run_id'], database=plan['database'],
             **binding, completed=[], created_at=now()))
    receipt.update(status='running', error=None)
    write_json(output, receipt)
    current_doc = None
    try:
        for c in plan['candidates']:
            current_doc = c['doc_id']
            previous = next((r for r in receipt['completed'] if r['doc_id'] == current_doc), None)
            with transaction(conn):
                row = load_document(conn, current_doc, lock=True)
                op = operation_id(plan, c)
                event = get_operation(conn, op)
                if event:
                    written = check_written(conn, plan, c)
                    if previous:
                        require(previous == written, 'WRITE_RECEIPT_ROW_MISMATCH')
                else:
                    require(previous is None, 'RECEIPT_COMPLETED_EVENT_MISSING')
                    require(row['identity_card_revision'] == c['old_revision'], 'PLAN_REVISION_STALE')
                    require(draft_hash(row['identity_card_draft_json']) == c['old_draft_hash'], 'PLAN_DRAFT_STALE')
                    require(digest(row_json(conn, current_doc)) == backups[current_doc]['old_row_hash'], 'PLAN_ROW_STALE')
                    new, failures = candidate_checked(conn, row, plan['config'])
                    require(not failures, 'WRITE_ELIGIBILITY_CHANGED')
                    require(draft_hash(new) == c['new_draft_hash'], 'PLAN_CANDIDATE_STALE')
                    mutate(conn, current_doc, action='extract', actor=plan['config']['actor'],
                        expected_revision=c['old_revision'], operation_id=op, reason=plan['config']['reason'])
                    written = check_written(conn, plan, c)
            # Commit precedes receipt fsync. On a crash, operation_id + exact row
            # and event checks above reconstruct this entry; no second mutation.
            if previous is None:
                receipt['completed'].append(written)
            receipt.update(written_count=len(receipt['completed']), updated_at=now())
            write_json(output, receipt)
        receipt.update(status='complete', written_count=len(receipt['completed']), updated_at=now())
        write_json(output, receipt)
        return receipt
    except BaseException as exc:
        receipt.update(status='failed', written_count=len(receipt['completed']), updated_at=now(),
            error=dict(doc_id=current_doc, code=str(exc) if isinstance(exc, GuardError) else type(exc).__name__))
        write_json(output, receipt)
        raise


def verify_plan(conn, plan_path, backup_path, receipt_path):
    with transaction(conn, readonly=True):
        plan, _, binding = load_bundle(conn, plan_path, backup_path)
        receipt = receipt_checked(read_json(receipt_path), plan, binding)
        failures, candidates = [], []
        for c in plan['candidates']:
            try:
                written = check_written(conn, plan, c)
                previous = next((r for r in receipt['completed'] if r['doc_id'] == c['doc_id']), None)
                require(previous == written, 'WRITE_RECEIPT_ROW_MISMATCH')
                candidates.append(written)
            except GuardError as exc:
                failures.append(dict(doc_id=c['doc_id'], code=str(exc)))
        docs, events, counts = document_inventory(conn), event_inventory(conn), formal_counts(conn)
        ids = {c['doc_id'] for c in plan['candidates']}
        changed = [dict(doc_id=i, before=plan['documents'].get(i), after=docs.get(i))
                   for i in sorted(set(docs) | set(plan['documents']))
                   if i not in ids and docs.get(i) != plan['documents'].get(i)]
        ops = {operation_id(plan, c) for c in plan['candidates']}
        added = {i: e for i, e in events.items() if i not in plan['identity_events']}
        own = {i: e for i, e in added.items() if e['operation_id'] in ops}
        other_events = [dict(event_id=i, **e) for i, e in added.items() if e['operation_id'] not in ops]
        modified_events = [dict(event_id=i, before=e, after=events.get(i))
            for i, e in plan['identity_events'].items() if events.get(i) != e]
        if len(own) != len(receipt['completed']) or len(candidates) != len(plan['candidates']):
            failures.append(dict(code='WRITTEN_EVENT_COUNT_MISMATCH'))
        if counts != plan['formal_counts']:
            failures.append(dict(code='FORMAL_COUNTS_CHANGED'))
        if any(e['before']['doc_id'] in ids for e in modified_events):
            failures.append(dict(code='CANDIDATE_HISTORY_CHANGED'))
        return dict(schema=SCHEMA, kind='verification', run_id=plan['run_id'], read_only=True,
            transaction_read_only='on', ok=not failures, failures=failures, candidates=candidates,
            formal_counts_before=plan['formal_counts'], formal_counts_after=counts,
            written_count=len(receipt['completed']), own_new_event_count=len(own),
            total_new_event_count=len(added), unrelated_new_events=other_events,
            modified_or_deleted_events=modified_events, other_document_changes=changed)


def restore_plan(conn, plan_path, backup_path, receipt_path, output, execute=False):
    with transaction(conn, readonly=True):
        plan, backups, binding = load_bundle(conn, plan_path, backup_path)
        receipt = receipt_checked(read_json(receipt_path), plan, binding)
    out = dict(schema=SCHEMA, kind='restore', run_id=plan['run_id'], execute=execute,
               restored=[], would_restore=[], skipped=[])
    for c in plan['candidates']:
        try:
            with transaction(conn, readonly=not execute):
                load_document(conn, c['doc_id'], lock=True if execute else False)
                event = get_operation(conn, operation_id(plan, c))
                if not event:
                    out['skipped'].append(dict(doc_id=c['doc_id'], code='OPERATION_NOT_PRESENT'))
                    continue
                written = check_written(conn, plan, c)
                previous = next((r for r in receipt['completed'] if r['doc_id'] == c['doc_id']), None)
                if previous:
                    require(previous == written, 'WRITE_RECEIPT_ROW_MISMATCH')
                b = backups[c['doc_id']]
                item = dict(doc_id=c['doc_id'], operation_id=operation_id(plan, c))
                if execute:
                    conn.execute('''UPDATE kb_documents SET identity_card_draft_json=%s::jsonb,
                        identity_card_revision=%s,identity_card_state=%s WHERE doc_id=%s''',
                        (json.dumps(b['old_draft'], ensure_ascii=True), b['old_revision'], b['old_state'], c['doc_id']))
                    deleted = conn.execute('DELETE FROM kb_document_identity_events WHERE operation_id=%s AND doc_id=%s',
                        (item['operation_id'], c['doc_id'])).rowcount
                    require(deleted == 1, 'RESTORE_EVENT_DELETE_MISMATCH')
                    require(digest(row_json(conn, c['doc_id'])) == b['old_row_hash'], 'RESTORE_ROW_HASH_MISMATCH')
            out['restored' if execute else 'would_restore'].append(item)
        except GuardError as exc:
            out['skipped'].append(dict(doc_id=c['doc_id'], code=str(exc)))
        except Exception as exc:
            out['error'] = dict(doc_id=c['doc_id'], code=type(exc).__name__)
            write_json(output, out)
            raise
        write_json(output, out)
    write_json(output, out)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('plan', 'backup', 'write', 'verify', 'restore'))
    parser.add_argument('--dsn-env', help='name of environment variable containing DSN; never printed')
    parser.add_argument('--config', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    if any(not str(a).isascii() for a in (argv if argv is not None else sys.argv[1:])):
        parser.error('ASCII_ARGUMENTS_REQUIRED')
    require(args.command == 'restore' or not args.execute, 'EXECUTE_ONLY_FOR_RESTORE')
    if args.command == 'plan':
        require(args.config is not None, 'CONFIG_REQUIRED')
    else:
        require(args.plan is not None, 'PLAN_REQUIRED')
    if args.command in {'write', 'verify', 'restore'}:
        require(args.backup is not None, 'BACKUP_REQUIRED')
    if args.command in {'verify', 'restore'}:
        require(args.receipt is not None, 'RECEIPT_REQUIRED')
    # Never overwrite an input artifact. write's output is intentionally reusable.
    check_output_path(args.output, (args.config, args.plan, args.backup, args.receipt), args.backup)
    if args.dsn_env:
        dsn = os.environ.get(args.dsn_env)
        require(bool(dsn), 'DSN_ENV_REQUIRED')
    else:
        from app.core.config import get_settings
        dsn = get_settings().pg_dsn
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        if args.command == 'plan':
            require(not args.output.exists(), 'PLAN_ALREADY_EXISTS')
            out = make_plan(conn, read_json(args.config))
            write_json(args.output, out)
        elif args.command == 'backup':
            out = backup_plan(conn, args.plan, args.output)
        elif args.command == 'write':
            out = write_plan(conn, args.plan, args.backup, args.output)
        elif args.command == 'verify':
            out = verify_plan(conn, args.plan, args.backup, args.receipt)
            write_json(args.output, out)
        else:
            out = restore_plan(conn, args.plan, args.backup, args.receipt, args.output, args.execute)
    print(json.dumps(dict(command=args.command, ok=out.get('ok', True),
        candidates=len(out.get('candidates', [])), written_count=out.get('written_count'),
        restored=len(out.get('restored', [])), skipped=len(out.get('skipped', []))), ensure_ascii=True))
    return 1 if out.get('ok') is False else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(ok=False, error=str(error) if isinstance(error, GuardError)
                              else type(error).__name__), ensure_ascii=True), file=sys.stderr)
        raise SystemExit(1)
