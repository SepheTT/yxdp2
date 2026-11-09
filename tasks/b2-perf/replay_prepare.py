"""Read-only packet preparation replay. Exports counts/timings only, never text.

Uses the real source enumeration, packet prepare, bound reader, receipt creation
and delivery registry. Only QA/receipt persistence is replaced with memory;
row locks are omitted on the read-only, repeatable-read business connection.
No network connection may be opened after that connection is established.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
import cProfile
from copy import deepcopy
import importlib
import json
import os
from pathlib import Path
import pstats
import re
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


class Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class ReplayConnection:
    """Only the two receipt tables can be mutated, exclusively in memory."""
    def __init__(self, connection):
        self.connection = connection
        self.qa, self.receipts = {}, {}
        self.queries = Counter()

    def execute(self, query, params=()):
        sql = ' '.join(query.split())
        self.queries[sql.split()[0]] += 1
        if sql.startswith('INSERT INTO patient_record_qa_runs('):
            qid, rid, context, _ = params
            self.qa[qid] = dict(qa_run_id=qid, general_run_id=rid, context_json=context)
            return Cursor()
        if sql.startswith('INSERT INTO patient_record_returned_sources('):
            ref, qid, payload = params
            self.receipts[ref] = dict(source_ref=ref, qa_run_id=qid, payload_json=payload)
            return Cursor()
        if sql.startswith('UPDATE patient_record_returned_sources SET payload_json='):
            qid, refs = params[:2]
            for ref in refs:
                row = self.receipts.get(ref)
                if row and row['qa_run_id'] == qid:
                    payload = json.loads(row['payload_json'])
                    payload['returned'] = True
                    row['payload_json'] = json.dumps(payload, ensure_ascii=False)
            return Cursor()
        if 'FROM patient_record_qa_runs WHERE qa_run_id=' in sql:
            row = self.qa.get(params[0])
            return Cursor([deepcopy(row)] if row and row['general_run_id'] == params[1] else [])
        if not sql.startswith(('SELECT ', 'SHOW ')):
            raise AssertionError('replay rejected non-read SQL')
        # SELECT FOR SHARE is prohibited in a read-only transaction. No live
        # row is modified; one repeatable-read snapshot freezes replay inputs.
        query = re.sub(r' FOR (?:SHARE|UPDATE)(?: OF \w+)?\s*$', '', query)
        return self.connection.execute(query, params)

    def commit(self):
        pass

    def rollback(self):
        pass

    @contextmanager
    def transaction(self):
        yield


class ReplayStopped(Exception):
    pass


def replay(conn, run_prefix, seconds, max_reads, profiling=False, optimized=False):
    from app.core.database import fetch_one, loads_json
    from app.services import patient_record_run_context as contexts
    from app.services import patient_record_snapshots as snapshots
    from app.services import packet_v2_input as inputs
    from app.services import per_check_packet_service as packets
    from app.services.check_items_contract import declaration, freeze, digest
    from app.services.knowledge_source_projection_service import HostReceiptRegistry
    from app.services.tool_runtime.bound_record_reader import BoundRecordReader
    from app.services.tool_runtime.bound_document_input import BoundDocumentInput
    from app.services.tool_runtime.document_delivery import DocumentDelivery
    from app.services.tool_runtime.registry import ToolDispatchResult
    from app.services.structured_table_result_service import TableRowAccumulator
    from app.services.skill_reference_scope_service import meta

    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id LIKE %s', (run_prefix+'%',))
    run_id = parent['run_id']
    frozen = loads_json(parent['options_json'], {})['_packet_execution']
    # These reproduction versions have no retrieval; refuse any new model or
    # embedding path rather than quietly changing the declared preparation.
    if frozen['references'] or any(c.get('references') for c in frozen['checks']):
        raise AssertionError('replay requires reference-free frozen version')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent['skill_version_id'],))
    version['_packet_snapshot'] = frozen
    context = json.loads(fetch_one(conn, 'SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (run_id,))['context_json'])
    registry = HostReceiptRegistry(request_id=run_id, run_id=run_id)
    registry.windowed_delivery = True
    ri = BoundDocumentInput.__new__(BoundDocumentInput)
    ri.conn, ri.run_id, ri.context, ri.version = conn, run_id, deepcopy(context), version
    ri.registry, ri.steps, ri.loop_budget = registry, [], None
    ri.source_rows, ri.per_object, ri.cancelled = True, True, lambda:False
    ri.delivery = DocumentDelivery(registry, None, ri.steps)
    reader = BoundRecordReader(conn, SimpleNamespace(run_id=run_id, user_id=context['user_id'], encounter_context=context), registry)
    ri.tool_set = SimpleNamespace(dispatch=lambda name,args:ToolDispatchResult(reader.read(args)))
    contract = declaration(version)
    profile = cProfile.Profile()
    original_load = snapshots.load_snapshot
    load_stats = dict(count=0, seconds=0.)
    read_stats = []
    full_start = time.monotonic()
    phase = 'enumeration'
    def load(*args, **kwargs):
        start = time.monotonic()
        try:
            return original_load(*args, **kwargs)
        finally:
            load_stats['count'] += 1
            load_stats['seconds'] += time.monotonic()-start
    def authority():
        if time.monotonic()-full_start >= seconds or max_reads and len(read_stats) >= max_reads:
            raise ReplayStopped()
        packets.authority(conn, acc, probe, allow_terminal=True)
    original_dispatch = ri.dispatch
    def dispatch(*args):
        start = time.monotonic()
        try:
            return original_dispatch(*args)
        finally:
            read_stats.append(dict(phase=phase, seconds=time.monotonic()-start))
    ri.dispatch = dispatch
    preparation = None
    stopped = False
    from contextlib import nullcontext
    from app.services.patient_record_bound_snapshot import reading_session
    with patch.object(snapshots, 'load_snapshot', load), (reading_session(context) if optimized else nullcontext()):
        if profiling:
            profile.enable()
        try:
            inspected = bool((meta(version).get('form_source') or {}).get('runtime_bridge'))
            ri.source_enumeration, ri.source_snapshot = snapshots.bound_source_rows(conn, context, contract['source_rows'], inspected_scope=inspected)
            ri.delivery.expected = ri.source_enumeration['objects']
            ri.delivery.expected_complete = True
            acc = TableRowAccumulator(registry=registry, run_id=run_id, item_contract=contract)
            acc.bind_items(ri, version['skill_version_id'])
            probe = dict(parent_coverage_hash=acc.item_snapshot['snapshot_hash'], version_snapshot_hash=frozen['snapshot_hash'])
            enumeration_seconds = time.monotonic()-full_start
            phase = 'prepare'
            prepare_start = time.monotonic()
            preparation = inputs.prepare(acc, frozen, acc.item_snapshot, authority)
        except ReplayStopped:
            stopped = True
        finally:
            profile.disable()
    elapsed = time.monotonic()-full_start
    top = sorted(pstats.Stats(profile).stats.items(), key=lambda v:v[1][3], reverse=True)[:35] if profiling else []
    public = dict(run_prefix=run_prefix, complete=not stopped, elapsed_seconds=elapsed,
        enumeration_seconds=enumeration_seconds, prepare_seconds=time.monotonic()-prepare_start,
        total_units=len(ri.source_snapshot['units']), source_rows=len(ri.source_enumeration['all_rows']),
        target_rows=len(acc.item_snapshot['objects']), read_count=len(read_stats), reads=read_stats,
        load_snapshot=load_stats, receipts=len(conn.receipts), qa_contexts=len(conn.qa),
        sql_counts=dict(conn.queries), model_calls=0, business_writes=0,
        profile=[dict(file=Path(k[0]).name,line=k[1],function=k[2],calls=v[1],self_seconds=v[2],cumulative_seconds=v[3]) for k,v in top])
    if preparation is not None:
        # Retain only a hash and counts, never source bytes. Receipt UUIDs and
        # timestamps are intentionally excluded so before/after can be compared.
        stable = []
        for m in preparation['materials']+preparation['narrative_sources']:
            m = deepcopy(m)
            if m.get('source'):
                for key in ('source_ref','qa_run_id','tool_call_id','returned_at'):
                    m['source'].pop(key,None)
            stable.append(m)
        public.update(material_count=len(preparation['materials']), narrative_count=len(preparation['narrative_sources']),
            material_hash=digest(stable),coverage=preparation['coverage']['originals'],gaps=len(preparation['coverage']['gaps']))
        # IDs are internal; persist coverage counts only.
        public['coverage'] = {k:len(v) if isinstance(v,list) else v for k,v in public['coverage'].items()}
    return public


def load_baseline(ref):
    """Load the relevant committed owners without changing this worktree."""
    for relative in ('patient_record_runtime_source','patient_record_run_context','patient_record_snapshots',
            'tool_runtime.bound_record_reader','per_check_packet_service'):
        module = importlib.import_module('app.services.'+relative)
        path = 'backend/app/services/'+relative.replace('.','/')+'.py'
        source = subprocess.run(['git','show',ref+':'+path],cwd=ROOT,check=True,capture_output=True,text=True).stdout
        exec(compile(source,path,'exec'),module.__dict__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--run-prefix', required=True)
    parser.add_argument('--seconds', type=float, default=900)
    parser.add_argument('--max-reads', type=int, default=0)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--optimized', action='store_true')
    parser.add_argument('--baseline-ref', help='Read committed baseline owners with git show; changes no checkout')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.optimized and args.baseline_ref:
        parser.error('--optimized and --baseline-ref are exclusive')
    from dotenv import dotenv_values
    import psycopg
    from psycopg.rows import dict_row
    env = dotenv_values(args.env_file)
    # Read only local storage configuration. No provider settings or secrets
    # other than the DSN enter application settings, logs or output.
    for key in ('STORAGE_ROOT','EXTERNAL_ARTIFACT_ROOT'):
        if env.get(key):
            os.environ[key] = env[key]
    os.environ['LLM_MOCK_MODE'] = 'true'
    with psycopg.connect(env['PG_DSN'], row_factory=dict_row,
            options='-c default_transaction_read_only=on -c default_transaction_isolation=repeatable\ read') as business:
        assert business.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        def forbidden(*_args, **_kwargs):
            raise AssertionError('replay forbids new network connections')
        with patch.object(socket.socket, 'connect', forbidden), patch.object(psycopg, 'connect', forbidden):
            if args.baseline_ref:
                load_baseline(args.baseline_ref)
            result = replay(ReplayConnection(business), args.run_prefix, args.seconds, args.max_reads, args.profile, args.optimized)
            result['code_ref'] = args.baseline_ref or 'working_tree'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('profile','reads','coverage')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
