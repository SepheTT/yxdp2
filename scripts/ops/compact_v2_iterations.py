#!/usr/bin/env python3
"""Lossless, opt-in migration of legacy packet-v2 rows (no model calls).

The atomic unit is one parent, not one page: installing shared storage while
leaving an inline sibling would make later retry writes unsafe on older readers.
Default: read-only dry-run. Receipts contain identifiers/hashes, never material.
Use the reviewed checkout's Python environment; configuration is read normally.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))

from app.core.database import dumps_json, loads_json, fetch_one, fetch_all
from app.services import packet_storage as codec, workflow_v2_iteration_store as store
from app.services.run_process_retention import TERMINAL, related_runs
from app.services.check_items_contract import digest
from app.services.common_result_exit_service import verify_submission
from app.services.per_check_packet_service import packet_seal_input, validate_resource

PROFILE = 'per_check_packet/v2'
COLUMNS = ('frozen_input_json', 'attempts_json', 'result_json')
PARENT_COLUMNS = 'run_id,status,skill_version_id,packet_shared_json,options_json,process_cleared_at'


class Rejected(ValueError):
    """Only fixed, material-free reason codes may enter this exception."""


class CommitOutcomeUnknown(RuntimeError):
    """Stop the sweep; resolve prepared hashes before retrying or reporting."""


def sha(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest() if value is not None else None


def hashes(row):
    return {c: sha(row.get(c)) for c in COLUMNS}


def byte_size(row):
    return sum(len((row.get(c) or '').encode('utf-8')) for c in COLUMNS)


def strict_json(value, expected):
    result = json.loads(value)  # Never use the tolerant reader to hide bad JSON.
    if not isinstance(result, expected):
        raise Rejected('invalid_json_shape')
    return result


def verify_seals(row, parent):
    resource = strict_json(row['frozen_input_json'], dict)
    validate_resource(resource, SimpleNamespace(run_id=row['parent_run_id']),
        {'snapshot_hash': resource['parent_coverage_hash']})
    if (resource['identity']['version_id'] != parent['skill_version_id']
            or resource['item_key'] != row['item_key']
            or row['item_key'] != digest(resource['identity'])):
        raise Rejected('packet_identity_drift')
    history = strict_json(row['attempts_json'], list)
    result = strict_json(row['result_json'], dict) if row.get('result_json') else None
    count = 0

    def check(submission, original_input, delivery):
        nonlocal count
        if (not verify_submission(submission, run_id=row['parent_run_id'],
                version_id=parent['skill_version_id'], original_input=original_input, check_input=True)
                or submission['output_object'].get('delivery_hash') != digest(delivery)):
            raise Rejected('seal_invalid')
        count += 1

    def check_result(saved, attempt):
        if isinstance(saved, dict) and saved.get('submission'):
            check(saved['submission'], packet_seal_input(dict(row, attempt=attempt), resource), saved.get('delivery'))

    check_result(result, row['attempt'])
    for attempt in history:
        number = attempt.get('attempt', row['attempt'])
        check_result(attempt.get('previous_result'), attempt.get('previous_attempt', number))
        for record in attempt.get('packet_responses', []):
            checkpoint = record.get('checkpoint') or {}
            signed = checkpoint.get('submission') or {}
            data = signed.get('output_object') or {}
            request = data.get('request') or {}
            original = dict(packet_seal_input(dict(row, attempt=number), resource),
                round_index=record['round'], request_id=request.get('request_id'))
            check(signed, original, checkpoint.get('delivery'))
            if data.get('response') != record.get('response'):
                raise Rejected('checkpoint_response_drift')
    return count


def shared_for(parent, resource, conn=None):
    if parent.get('process_cleared_at'):
        raise Rejected('process_expired')
    if parent.get('packet_shared_json'):
        shared = codec.expand_shared(parent, conn=conn)
        if not shared or any(k not in shared for k in codec.FIELDS):
            raise Rejected('shared_owner_unusable')
        return parent['packet_shared_json'], shared
    payload = dumps_json(codec.shared_payload(*(resource[k] for k in codec.FIELDS)))
    shared = codec.expand_shared(dict(parent, packet_shared_json=payload))
    if any(codec.wire_hash(shared[k]) != codec.wire_hash(resource[k]) for k in codec.FIELDS):
        raise Rejected('shared_owner_drift')
    return payload, shared


def compact_row(row, parent, shared):
    """Candidate -> existing hydrate path -> exact original bytes, before SQL."""
    resource = strict_json(row['frozen_input_json'], dict)
    if resource.get('process_cleared'):
        raise Rejected('process_expired')
    if '_packet_shared' in resource:
        full = codec.hydrate_row(None, row, shared)
        verify_seals(full, parent)
        return None, dict(already_compact=True)
    attempts = strict_json(row['attempts_json'], list)
    result = strict_json(row['result_json'], dict) if row.get('result_json') else None
    seal_count = verify_seals(row, parent)
    candidate = dict(row, frozen_input_json=dumps_json(codec.freeze_resource(resource)),
        attempts_json=dumps_json(codec.pack_attempts(attempts, resource)),
        result_json=dumps_json(codec.pack_result(result, resource, attempts)) if result is not None else None)
    full = codec.hydrate_row(None, candidate, shared)
    if any(full.get(c) != row.get(c) for c in COLUMNS):
        raise Rejected('roundtrip_bytes_drift')
    if (digest(loads_json(full['attempts_json'], [])) != digest(attempts)
            or digest(loads_json(full['result_json'], None)) != digest(result)):
        raise Rejected('roundtrip_digest_drift')
    request_hash = codec.wire_hash(resource['request'])
    if codec.wire_hash(loads_json(full['frozen_input_json'], {})['request']) != request_hash:
        raise Rejected('request_wire_drift')
    return candidate, dict(before=hashes(row), after=hashes(candidate),
        request_sha256=request_hash, attempts_digest=digest(attempts), result_digest=digest(result),
        seals=seal_count, before_bytes=byte_size(row), after_bytes=byte_size(candidate))


class Receipt:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.stream = os.fdopen(fd, 'a', encoding='utf-8')

    def __call__(self, value):
        self.stream.write(json.dumps(value, ensure_ascii=False) + '\n')
        self.stream.flush()
        os.fsync(self.stream.fileno())  # Prepared receipt survives a crash at commit.

    def close(self):
        self.stream.close()


def process_parent(conn, run_id, *, apply=False, emit=lambda _: None, transaction_seconds=120,
                   min_free_bytes=0, disk_path='/', before_commit=lambda: None, expected_rows=None):
    started = time.monotonic()
    prepared = []
    entering_commit = False
    count = already = savings = shared_added = 0
    try:
        # Connection is autocommit; all mutations for a parent commit together.
        with conn.transaction(), ExitStack() as locks:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='30s'")
            if not apply:
                conn.execute('SET TRANSACTION READ ONLY')
            ids = related_runs(conn, run_id)
            if apply and not all(locks.enter_context(store.executor_lock(conn, rid)) for rid in ids):
                raise Rejected('executor_busy')
            family = fetch_all(conn, 'SELECT run_id,status FROM general_runs WHERE run_id=ANY(%s) ORDER BY run_id' +
                (' FOR UPDATE NOWAIT' if apply else ''), (ids,))
            if len(family) != len(ids) or any(r['status'] not in TERMINAL for r in family):
                raise Rejected('active_related_run')
            if fetch_one(conn, "SELECT 1 AS found FROM workflow_v2_iteration_items WHERE parent_run_id=ANY(%s) AND status IN ('pending','running') LIMIT 1", (ids,)):
                raise Rejected('unfinished_related_page')
            parent = fetch_one(conn, 'SELECT ' + PARENT_COLUMNS + ' FROM general_runs WHERE run_id=%s', (run_id,))
            if not parent:
                raise Rejected('parent_missing')
            owner_was_empty = not parent.get('packet_shared_json')
            keys = fetch_all(conn, 'SELECT iteration_node_id,item_index FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile=%s ORDER BY iteration_node_id,item_index', (run_id, PROFILE))
            payload = shared = None
            for key in keys:
                if time.monotonic() - started > transaction_seconds:
                    raise Rejected('transaction_deadline')
                if apply and shutil.disk_usage(disk_path).free < min_free_bytes:
                    raise Rejected('disk_reserve')
                row = fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s' +
                    (' FOR UPDATE NOWAIT' if apply else ''), (run_id, key['iteration_node_id'], key['item_index']))
                resource = strict_json(row['frozen_input_json'], dict)
                if shared is None:
                    payload, shared = shared_for(parent, resource, conn)
                candidate, proof = compact_row(row, parent, shared)
                if candidate is None:
                    already += 1
                    continue
                if apply and expected_rows is not None and expected_rows.get(
                        (run_id, key['iteration_node_id'], key['item_index'])) != proof['before']:
                    raise Rejected('backup_preimage_mismatch')
                if apply:
                    # Budget uncompressed new values plus WAL, beyond the
                    # retained free-space floor; compressed writes are smaller.
                    pending_bytes = proof['after_bytes'] + (len(payload.encode('utf-8'))
                        if not parent.get('packet_shared_json') else 0)
                    if shutil.disk_usage(disk_path).free < min_free_bytes + 2 * pending_bytes:
                        raise Rejected('disk_reserve')
                if apply and not parent.get('packet_shared_json'):
                    # Only NULL/empty owner is ever replaced. Options stay byte-identical.
                    owner = dict(kind='owner_prepared', parent_run_id=run_id,
                        original_packet_shared_json=parent.get('packet_shared_json'),
                        shared_after_sha256=sha(payload), options_sha256=sha(parent['options_json']))
                    emit(owner)
                    conn.execute('UPDATE general_runs SET packet_shared_json=%s WHERE run_id=%s', (payload, run_id))
                    parent['packet_shared_json'] = payload
                    persisted_shared = codec.load_shared(conn, run_id)
                    if codec.wire_hash(persisted_shared) != codec.wire_hash(shared):
                        raise Rejected('persisted_shared_drift')
                    shared = persisted_shared
                proof = dict(kind='row_prepared', parent_run_id=run_id, **key, **proof)
                if apply:
                    emit(proof)
                    conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s,attempts_json=%s,result_json=%s WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s',
                        (*(candidate[c] for c in COLUMNS), run_id, key['iteration_node_id'], key['item_index']))
                    persisted = fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s',
                        (run_id, key['iteration_node_id'], key['item_index']))
                    restored = codec.hydrate_row(conn, persisted)
                    if restored != row or verify_seals(restored, parent) != proof['seals']:
                        raise Rejected('persisted_roundtrip_drift')
                prepared.append(proof)
                count += 1
                savings += proof['before_bytes'] - proof['after_bytes']
                del row, resource, candidate
            if count and owner_was_empty:
                shared_added = len(payload.encode('utf-8'))
            if time.monotonic() - started > transaction_seconds:
                raise Rejected('transaction_deadline')
            if apply:
                before_commit()  # Fault injection tests verify rollback at this boundary.
                entering_commit = True
        outcome = dict(kind='parent_committed' if apply else 'parent_dry_run', parent_run_id=run_id,
            rows=count, already_compact=already, logical_saved_bytes=savings,
            owner_added_bytes=shared_added, seconds=round(time.monotonic() - started, 3))
        if not apply:
            for proof in prepared:
                emit(dict(proof, kind='row_dry_run'))
        emit(outcome)
        return outcome
    except Exception as exc:
        if apply and entering_commit:
            # COMMIT or its trailing receipt can fail after durable success.
            # Do not misreport this parent as skipped and continue mutating.
            raise CommitOutcomeUnknown('reconcile_prepared_hashes') from None
        # A failing page also rolls back its siblings and newly installed owner.
        reason = str(exc) if isinstance(exc, Rejected) else type(exc).__name__
        outcome = dict(kind='parent_skipped', parent_run_id=run_id, reason=reason,
            rows=0, seconds=round(time.monotonic() - started, 3))
        emit(outcome)
        return outcome


def migrate(conn, *, batch_size=5, max_runs=None, **kwargs):
    cursor = ''
    total = dict(parents=0, rows=0, already_compact=0, skipped={}, logical_saved_bytes=0, owner_added_bytes=0)
    while max_runs is None or total['parents'] < max_runs:
        limit = min(batch_size, max_runs - total['parents']) if max_runs is not None else batch_size
        parents = fetch_all(conn, 'SELECT DISTINCT parent_run_id FROM workflow_v2_iteration_items WHERE profile=%s AND parent_run_id>%s ORDER BY parent_run_id LIMIT %s', (PROFILE, cursor, limit))
        if not parents:
            break
        for entry in parents:
            cursor = entry['parent_run_id']
            outcome = process_parent(conn, cursor, **kwargs)
            total['parents'] += 1
            if outcome['kind'] == 'parent_skipped':
                reason = outcome['reason']
                total['skipped'][reason] = total['skipped'].get(reason, 0) + 1
            else:
                for name in ('rows', 'already_compact', 'logical_saved_bytes', 'owner_added_bytes'):
                    total[name] += outcome[name]
    total['net_logical_saved_bytes'] = total['logical_saved_bytes'] - total['owner_added_bytes']
    return total


def verify_backup(path, conn):
    manifest = json.loads(Path(path).read_text())
    archive = Path(manifest['path'])
    with archive.open('rb') as stream:
        hashed = hashlib.file_digest(stream, 'sha256').hexdigest()
    identity = fetch_one(conn, 'SELECT current_database() AS database,inet_server_addr()::text AS host,inet_server_port() AS port')
    if (hashed != manifest['sha256'] or manifest['database'] != identity['database']
            or manifest.get('table') != 'public.workflow_v2_iteration_items'
            or manifest.get('list_verified') is not True
            or identity['host'] not in ('127.0.0.1/32', '::1/128') or identity['port'] != 5432):
        raise Rejected('backup_or_local_identity_invalid')
    inventory_path = Path(manifest['inventory_path'])
    inventory_bytes = inventory_path.read_bytes()
    if hashlib.sha256(inventory_bytes).hexdigest() != manifest['inventory_sha256']:
        raise Rejected('backup_inventory_invalid')
    inventory = json.loads(inventory_bytes)
    expected = {(r['parent_run_id'], r['iteration_node_id'], r['item_index']): r['hashes'] for r in inventory}
    if len(expected) != len(inventory):
        raise Rejected('backup_inventory_duplicate')
    return manifest['sha256'], expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--batch-size', type=int, default=5)
    parser.add_argument('--max-runs', type=int)
    parser.add_argument('--transaction-seconds', type=float, default=120)
    parser.add_argument('--min-free-gib', type=float, default=15)
    parser.add_argument('--receipt', required=True)
    parser.add_argument('--backup-manifest')
    args = parser.parse_args()
    if args.batch_size < 1 or (args.max_runs is not None and args.max_runs < 1) or args.transaction_seconds <= 0 or args.min_free_gib < 0:
        parser.error('invalid bounds')
    if args.apply and not args.backup_manifest:
        parser.error('--apply requires --backup-manifest')
    from app.core.config import get_settings
    import psycopg
    from psycopg.rows import dict_row
    receipt = Receipt(args.receipt)
    try:
        with psycopg.connect(get_settings().pg_dsn, autocommit=True, row_factory=dict_row,
                application_name='compact-v2-iterations') as conn:
            backup_sha256, expected_rows = verify_backup(args.backup_manifest, conn) if args.apply else (None, None)
            receipt(dict(kind='start', apply=args.apply, backup_sha256=backup_sha256))
            result = migrate(conn, apply=args.apply, batch_size=args.batch_size, max_runs=args.max_runs,
                transaction_seconds=args.transaction_seconds, min_free_bytes=int(args.min_free_gib * 2**30),
                expected_rows=expected_rows, emit=lambda row: receipt(dict(row, backup_sha256=backup_sha256)))
            receipt(dict(kind='summary', **result))
            print(json.dumps(result, ensure_ascii=False))
    finally:
        receipt.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__}), file=sys.stderr)
        sys.exit(1)
