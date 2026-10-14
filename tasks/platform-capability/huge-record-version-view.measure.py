"""Bounded, read-only measurement. Emit timings/counts only, never clinical text."""
import json
import resource
import signal
import time
import sys
import ast
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from app.core.database import get_conn, fetch_one
from app.services import patient_record_versions as versions
from app.services import patient_record_snapshots as snapshots
from app.services import patient_record_processing as parsing
from app.services import patient_record_facts_storage as facts
from app.services import patient_record_structure_storage as structure

KEEP = '5d9a8e1a-d759-48f0-a8b6-15d53c12243e'
events = []

def timed(name, fn):
    def wrapped(*args, **kwargs):
        start = time.perf_counter()
        outcome = 'ok'
        try:
            return fn(*args, **kwargs)
        except BaseException:
            outcome = 'interrupted_or_error'
            raise
        finally:
            event = dict(step=name, seconds=round(time.perf_counter()-start, 6),
                         outcome=outcome, peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1048576, 2))
            events.append(event)
            print(json.dumps(event), flush=True)
    return wrapped

original_fetch_one = snapshots.fetch_one
def measured_fetch_one(conn, sql, params):
    if 'patient_record_structures' in sql:
        name='SQL.directory_state_and_coverage'
    elif 'patient_record_snapshot_imports' in sql:
        name='SQL.import_status'
    elif 'encounter_versions' in sql:
        name='SQL.version_metadata'
    else:
        name='SQL.other'
    return timed(name, original_fetch_one)(conn, sql, params)

def interrupt(*_):
    raise KeyboardInterrupt('bounded measurement')

signal.signal(signal.SIGALRM, interrupt)
if '--compare' in sys.argv:
    original=subprocess.run(['git','show','cb74fe863:backend/app/services/patient_record_snapshots.py'],
                            check=True,capture_output=True,text=True).stdout
    node=next(n for n in ast.parse(original).body if isinstance(n,ast.FunctionDef) and n.name=='build_directory')
    scope=dict(snapshots.__dict__)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'<baseline build_directory>','exec'),scope)
    baseline=scope['build_directory']
    for offset in range(8):
        details=[dict(id=str(i),data_source=('LONGTERM_ORDER','COURSE_RECORD','UNRECOGNIZED')[(i+offset)%3],
                      data_content='x' if (i+offset)%5 else '',visit_date=None) for i in range(1000)]
        units=[]
        for detail in (details if offset%2 else list(reversed(details))):
            if detail['data_content']:
                for part in range(1+(offset%2)):
                    units.append(dict(unit_id='u'+str(len(units)),order_index=len(units),page_no=None,
                                      source=dict(locator=dict(detail_id=detail['id']))))
        payload=SimpleNamespace(data=details)
        assert baseline(payload,{},units,'s')==snapshots.build_directory(payload,{},units,'s')
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        nodes=conn.execute("""SELECT n->>'source_code' AS source_code,n->>'document_type' AS document_type,
            n->>'type_status' AS type_status FROM patient_record_structures s,
            LATERAL json_array_elements(s.result_json::json->'items') n
            WHERE s.version_id=%s AND s.status='complete'""",(KEEP,)).fetchall()
        conn.rollback()
    mismatch=sum(n['document_type']!=snapshots.SOURCE_TYPES.get(n['source_code'],'未识别') or
                 n['type_status']!=('确定' if n['source_code'] in snapshots.SOURCE_TYPES else '待核对') for n in nodes)
    print(json.dumps(dict(baseline_equivalent_cases=8,details_per_case=1000,stored_nodes=len(nodes),
                         persisted_nodes_differing_from_baseline_type_rules=mismatch)),flush=True)
    sys.exit(0)
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    conn.execute("SET LOCAL statement_timeout='30s'")
    row = fetch_one(conn, '''SELECT v.*,f.stored_path,f.storage_backend,f.storage_key
        FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE version_id=%s''', (KEEP,))
    print(json.dumps(dict(module=versions.__file__, status=row['status'], revision=row['revision'],
                         has_encounter=bool(row['encounter_id']))), flush=True)
    with patch.multiple(snapshots, **{name: timed(name, getattr(snapshots, name)) for name in
            ('file_hash', 'read_original', 'build_units', 'build_manifest', 'load_snapshot',
             'build_directory', 'snapshot_directory', 'snapshot_readiness', 'progress')}), \
         patch.object(snapshots, 'fetch_one', measured_fetch_one), \
         patch.object(structure, 'read_artifact', timed('directory.read_artifact', structure.read_artifact)), \
         patch.object(parsing, 'bound_run', timed('bound_run', parsing.bound_run)), \
         patch.object(facts, 'progress', timed('facts.progress', facts.progress)):
        signal.alarm(90)
        try:
            if '--full' in sys.argv:
                snap = snapshots.load_snapshot(conn, row)
                print(json.dumps(dict(details=len(snap['payload'].data), units=len(snap['units']))), flush=True)
                directory = snapshots.snapshot_directory(conn, row, snap)
                print(json.dumps(dict(details=len(snap['payload'].data), units=len(snap['units']),
                                      directory_status=directory['document_structure']['status'])), flush=True)
            else:
                result = timed('processing_view', versions.processing_view)(conn, row)
                print(json.dumps(dict(result_status=result['recognition']['status'])), flush=True)
        except KeyboardInterrupt:
            print(json.dumps(dict(bounded_timeout_seconds=90)), flush=True)
        except ValueError as exc:
            if str(exc) != 'SNAPSHOT_DIRECTORY_CORRUPT':
                raise
            frame = exc.__traceback__
            while frame and frame.tb_frame.f_code.co_name != 'snapshot_directory':
                frame = frame.tb_next
            local = frame.tb_frame.f_locals
            actual, expected = local['artifact'], local['expected']
            stored = json.loads(local['row']['result_json'])
            result = local['result']
            changed_fields = sorted({key for a, b in zip(stored['items'],result['items'])
                                     for key in set(a)|set(b) if a.get(key)!=b.get(key)})
            print(json.dumps(dict(integrity_error=str(exc),
                artifact_mismatch_keys=[k for k in set(actual)|set(expected) if actual.get(k)!=expected.get(k)],
                directory_mismatch_keys=[k for k in set(stored)|set(result) if stored.get(k)!=result.get(k)],
                directory_changed_fields=changed_fields,
                stored_nodes=len(stored['items']), rebuilt_nodes=len(result['items']),
                state_ruleset_matches=json.loads(local['row']['state_json']).get('ruleset')==snapshots.DIRECTORY_RULESET)), flush=True)
        finally:
            signal.alarm(0)
        timed('facts.progress.standalone', facts.progress)(conn, row['parse_run_id'])
    conn.rollback()
