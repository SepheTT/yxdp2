"""Durable patient-only structure annotations, with one bounded step per lease."""
from __future__ import annotations
import asyncio
import hashlib
import json
from pathlib import Path
import time
import uuid
from psycopg.errors import UndefinedTable

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services import patient_record_processing as parsing
from app.services import patient_record_structure as structure
from app.services.patient_record_models import call_model
from app.services.document_ir_repository_service import parse_run_dir

from app.services import patient_record_job_process as jobs

LEASE_SECONDS=parsing.LEASE_SECONDS
# One job keeps stepping instead of waiting a dispatch tick per step; the budget bounds how long
# it holds the shared single-slot record queue (OCR batches wait behind it).
STEP_BUDGET_SECONDS=120


def manifest(conn,run):
    source=fetch_one(conn,"SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.parse_run_id=%s AND v.source_kind='mda_medcase'",(run,))
    if source:
        from app.services.patient_record_snapshots import load_snapshot
        try:
            snap=load_snapshot(conn,source)
            return True,snap['input_hash'],snap['manifest']['units']
        except ValueError as exc:
            if str(exc)=='SNAPSHOT_NOT_READY': return False,None,[]
            raise
    rows=parsing.page_rows(conn,run)
    ready=bool(rows) and all(r['status'] in parsing.TERMINAL for r in rows)
    payload=[{k:r[k] for k in ('page_no','status','artifact_sha256')} for r in rows]
    digest=hashlib.sha256(parsing.encode({'pages':payload,'ruleset':structure.RULESET}).encode()).hexdigest()
    return ready,digest,rows


def unreadable_pages(rows):
    return bool(rows) and all(r['status']=='failed' for r in rows)


def schedule(conn,version):
    if version.get('source_kind') == 'mda_medcase':
        from app.services.patient_record_snapshots import load_snapshot, publish_directory
        try: snapshot=load_snapshot(conn,version)
        except ValueError as exc:
            if str(exc)=='SNAPSHOT_NOT_READY': return None
            raise
        existing=current_row(conn,version["version_id"],version["parse_run_id"])
        if existing and existing["status"]=="complete": return existing["structure_id"]
        publish_directory(conn,version,snapshot)
        if version['encounter_id']:
            from app.services.patient_record_versions import refresh_local
            refresh_local(conn,version['encounter_id'])
        return current_row(conn,version['version_id'],version['parse_run_id'])['structure_id']
    try:
        run=parsing.bound_run(conn,version)
    except ValueError:
        # A rejected M2 source must still be allowed to persist its failed page status.
        # No structure task can be built for an invalid upload/run binding.
        return None
    ready,digest,rows=manifest(conn,run['parse_run_id'])
    if not ready: return None
    now=utc_now_iso(); sid=uuid.uuid4().hex
    # Every page failed recognition: there is nothing to structure, so the task is
    # settled here rather than queued as work. Retried pages yield a new input hash.
    unreadable=unreadable_pages(rows)
    execute(conn,"""INSERT INTO patient_record_structures(structure_id,version_id,parse_run_id,input_hash,status,error_code,
        state_json,created_at,updated_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(version_id,parse_run_id,input_hash) DO NOTHING""",
        (sid,version['version_id'],run['parse_run_id'],digest,'failed' if unreadable else 'pending',
         'STRUCTURE_NO_READABLE_PAGES' if unreadable else None,parsing.encode({'ruleset':structure.RULESET}),now,now))
    row=fetch_one(conn,'SELECT * FROM patient_record_structures WHERE version_id=%s AND parse_run_id=%s AND input_hash=%s FOR UPDATE',
                  (version['version_id'],run['parse_run_id'],digest))
    complete=False
    if row['status']=='superseded':
        # Superseding preserves checkpoints, but does not preserve the old status.
        # Reuse only a provably finished publication; otherwise start a fresh job
        # on the same ID (fact generations may still reference it).
        try:
            state=json.loads(row['state_json'])
            if isinstance(state,dict) and state.get('ruleset')==structure.RULESET and state.get('complete') is True:
                complete=json.loads(row['result_json'])==completed_result(row,state)
        except (ValueError,TypeError,KeyError):
            pass
        execute(conn,"""UPDATE patient_record_structures SET status=%s,state_json=%s,result_json=%s,
            artifact_path=%s,artifact_sha256=%s,attempts=0,lease_token=NULL,lease_until=0,
            error_code=NULL,updated_at=%s WHERE structure_id=%s AND status='superseded'""",
            ('complete' if complete else 'pending',row['state_json'] if complete else parsing.encode({'ruleset':structure.RULESET}),
             row['result_json'] if complete else None,row['artifact_path'] if complete else None,
             row['artifact_sha256'] if complete else None,now,row['structure_id']))
    if complete:
        # A verified #1296 revival is already a publication. Switch atomically,
        # just as publish() does, without changing its IDs or fact references.
        supersede_others(conn,version['version_id'],run['parse_run_id'],row['structure_id'])
    else:
        execute(conn,"""UPDATE patient_record_structures SET status='superseded',lease_token=NULL,updated_at=%s
            WHERE version_id=%s AND parse_run_id=%s AND input_hash<>%s AND status IN ('pending','running')""",
            (now,version['version_id'],run['parse_run_id'],digest))
    return row['structure_id']


def supersede_others(conn,version_id,run,sid):
    """Caller publishes the replacement and retires old rows in one transaction."""
    execute(conn,"""UPDATE patient_record_structures SET status='superseded',lease_token=NULL,updated_at=%s
        WHERE version_id=%s AND parse_run_id=%s AND structure_id<>%s AND status<>'superseded'""",
        (utc_now_iso(),version_id,run,sid))
    from app.services import patient_record_fact_maintenance as maintenance
    execute(conn, """UPDATE patient_record_structures SET state_json=jsonb_set(state_json::jsonb,
        '{facts_maintenance,status}', '"superseded"'::jsonb)::text
        WHERE version_id=%s AND parse_run_id=%s AND structure_id<>%s
        AND state_json::jsonb->'facts_maintenance'->>'status' IN ('requested','pending','running')""",
        (version_id,run,sid))
    maintenance.register(conn,version_id,run,sid)


def schedule_run(conn,run):
    for v in fetch_all(conn,'SELECT * FROM encounter_versions WHERE parse_run_id=%s',(run,)):
        schedule(conn,v)


def pending_versions(*, after=''):
    from app.services.patient_record_snapshots import DIRECTORY_RULESET, DIRECTORY_RULESETS
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn,"""SELECT v.version_id FROM encounter_versions v
            JOIN document_parse_runs r ON r.parse_run_id=v.parse_run_id
            WHERE v.status='active' AND (
                (v.source_kind='mda_medcase' AND r.parse_status='success' AND NOT EXISTS
                    (SELECT 1 FROM patient_record_structures s WHERE s.version_id=v.version_id
                        AND s.parse_run_id=v.parse_run_id AND s.status<>'superseded'
                        AND s.state_json::jsonb->>'ruleset'=COALESCE(
                            %s::jsonb->>(v.source_metadata_json->>'directory_types_version'),%s))) OR
                (v.source_kind='pdf' AND r.parse_status IN ('success','partial','failed') AND NOT EXISTS
                    (SELECT 1 FROM patient_record_structures s WHERE s.version_id=v.version_id
                        AND s.parse_run_id=v.parse_run_id AND s.status<>'superseded'
                        AND s.state_json::jsonb->>'ruleset'=%s)))""",
            (parsing.encode(DIRECTORY_RULESETS),DIRECTORY_RULESET,structure.RULESET),key='version_id',after=after)


def prepare_structure(version_id):
    with get_conn() as conn:
        version=jobs.locked_version(conn,version_id)
        if not version: return
        existing=current_row(conn,version_id,version['parse_run_id'])
        ruleset=structure.RULESET
        if version.get('source_kind')=='mda_medcase':
            from app.services.patient_record_snapshots import directory_ruleset
            ruleset=directory_ruleset(version)
        if existing and existing['status']!='superseded' and json.loads(existing['state_json']).get('ruleset')==ruleset:
            # A PDF rollback may select an already-complete row while another
            # ruleset is running. schedule() cancels that unfinished work only.
            # HIS publishes synchronously, so duplicate preparation needs no IO.
            if existing['status']!='complete' or version.get('source_kind')=='mda_medcase': return
        schedule(conn,version)
        conn.commit()


async def run_schedule_structure(ctx,version_id):
    await jobs.run_child(prepare_structure,(version_id,),seconds=ctx.get('record_job_seconds',parsing.JOB_SECONDS))


def pending(*, after=''):
    # A fully failed run needs no model work, so its task settles even for a voided version.
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn,"""SELECT s.structure_id FROM patient_record_structures s
            JOIN encounter_versions v ON v.version_id=s.version_id
            JOIN document_parse_runs r ON r.parse_run_id=s.parse_run_id
            WHERE (v.status='active' OR r.parse_status='failed')
            AND (s.status='pending' OR (s.status='running' AND s.lease_until<%s))""",(time.time(),),
            key='structure_id',after=after,limit=jobs.JOB_LIMIT)


def claim(sid):
    with get_conn() as conn:
        locked=fetch_one(conn,"SELECT structure_id FROM patient_record_structures WHERE structure_id=%s FOR UPDATE SKIP LOCKED",(sid,))
        if not locked: return None
        execute(conn,"""UPDATE patient_record_structures SET
            status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,
            error_code='STRUCTURE_WORKER_INTERRUPTED',lease_token=NULL,updated_at=%s
            WHERE structure_id=%s AND status='running' AND lease_until<%s""",(utc_now_iso(),sid,time.time()))
        row=fetch_one(conn,"""UPDATE patient_record_structures SET status='running',lease_token=%s,
            lease_until=%s,attempts=attempts+1,updated_at=%s WHERE structure_id=%s AND status='pending' RETURNING *""",
            (uuid.uuid4().hex,time.time()+LEASE_SECONDS,utc_now_iso(),sid))
        conn.commit()
        return row


def load_input(conn,version):
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import load_snapshot
        return load_snapshot(conn,version)
    run=parsing.bound_run(conn,version)
    ready,digest,rows=manifest(conn,run['parse_run_id'])
    if not ready: raise ValueError('STRUCTURE_INPUT_NOT_READY')
    pages=[]; failed=[]; raw_count=0
    for row in rows:
        transcript={}
        if row['artifact_path']:
            path=Path(row['artifact_path'])
            if parsing.file_hash(path)!=row['artifact_sha256']: raise ValueError('PAGE_ARTIFACT_MISSING_OR_CORRUPT')
            transcript=json.loads(path.read_text())
        if row['status']=='failed': failed.append(row['page_no'])
        raw=fetch_all(conn,'SELECT * FROM document_content_units WHERE parse_run_id=%s AND page_no=%s ORDER BY order_index,unit_id',
                      (run['parse_run_id'],row['page_no']))
        units=[]
        for u in raw:
            item={k:v for k,v in u.items() if not k.endswith('_json')}
            item.update({k[:-5]:json.loads(v) if v is not None else None for k,v in u.items() if k.endswith('_json')})
            item['source'].update(version_id=version['version_id'],parse_run_id=run['parse_run_id'])
            units.append(item)
        raw_count+=len(units)
        pages.append((transcript,units))
    units,roles=structure.reading_input(pages)
    if len(units)+len(roles)!=raw_count: raise ValueError('STRUCTURE_RAW_COVERAGE_INVALID')
    return {'version_id':version['version_id'],'parse_run_id':run['parse_run_id'],'input_hash':digest,
            'units':units,'roles':roles,'failed_pages':failed,'raw_units':raw_count}


def read_artifact(row):
    try:
        path=Path(row['artifact_path'])
        if parsing.file_hash(path)!=row['artifact_sha256']: raise ValueError('hash')
        data=json.loads(path.read_text())
        if any(data[k]!=row[k] for k in ('version_id','parse_run_id','input_hash')): raise ValueError('binding')
        return data
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise ValueError('STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT') from exc


def completed_result(row,state):
    """Reconstruct a complete PDF publication from its bound, verified input."""
    snapshot=read_artifact(row)
    coverage=structure.validate_coverage(snapshot['units'],snapshot['roles'],state['nodes'])
    if coverage['raw_units_accounted']!=snapshot['raw_units']: raise ValueError('STRUCTURE_RAW_COVERAGE_INVALID')
    nodes=[{**n,'document_id':row['structure_id']+':'+str(i)} for i,n in enumerate(state['nodes'])]
    result={'items':nodes,'coverage':coverage,'failed_pages':snapshot['failed_pages'],'roles':snapshot['roles']}
    if state.get('limit_hits'):
        result['limit_hits'] = state['limit_hits']
    return result


def publish(job,state,artifact):
    with get_conn() as conn:
        fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(job['parse_run_id'],))
        current=fetch_one(conn,"""SELECT * FROM patient_record_structures WHERE structure_id=%s
            AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""",
            (job['structure_id'],job['lease_token'],time.time()))
        if not current: return False
        ready,digest,_=manifest(conn,job['parse_run_id'])
        if not ready or digest!=job['input_hash']:
            execute(conn,"UPDATE patient_record_structures SET status='superseded',lease_token=NULL,updated_at=%s WHERE structure_id=%s",
                    (utc_now_iso(),job['structure_id']))
            conn.commit(); return False
        if artifact:
            execute(conn,'UPDATE patient_record_structures SET artifact_path=%s,artifact_sha256=%s WHERE structure_id=%s',
                    (*artifact,job['structure_id']))
        result=None
        if state.get('complete'):
            result=completed_result({**job,**({'artifact_path':artifact[0],'artifact_sha256':artifact[1]} if artifact else {})},state)
        execute(conn,"""UPDATE patient_record_structures SET state_json=%s,result_json=%s,status=%s,
            attempts=0,error_code=NULL,lease_token=NULL,updated_at=%s WHERE structure_id=%s""",
            (parsing.encode(state),parsing.encode(result) if result else None,'complete' if result else 'pending',
             utc_now_iso(),job['structure_id']))
        if result:
            supersede_others(conn,job['version_id'],job['parse_run_id'],job['structure_id'])
        conn.commit()
        if result:
            from app.services.patient_record_sourceqa_jobs import schedule_terminal
            schedule_terminal(conn,job['version_id'])
            # A failed M4 enqueue must never roll back the readable M3 directory.
            # The fact dispatcher backfills completed directories independently.
            from app.services.patient_record_facts_storage import schedule_version
            try:
                schedule_version(conn,job['version_id'])
                conn.commit()
            except Exception:
                conn.rollback()
                import logging
                logging.getLogger(__name__).warning('FACT_SCHEDULE_DEFERRED')
        return True


def prior_publication(conn,version_id,run):
    """The complete publication under the one declared previous ruleset, or None (ask the model)."""
    ruleset=structure.INHERITS_FROM.get(structure.RULESET)
    if not ruleset: return None
    row=fetch_one(conn,"""SELECT structure_id,state_json FROM patient_record_structures
        WHERE version_id=%s AND parse_run_id=%s AND status='complete' AND state_json::jsonb->>'ruleset'=%s
        ORDER BY updated_at DESC,created_at DESC,structure_id DESC LIMIT 1""",(version_id,run,ruleset))
    if not row: return None
    state=json.loads(row['state_json'])
    if state.get('ruleset')!=ruleset or state.get('complete') is not True: return None
    return {'structure_id':row['structure_id'],'state':state}


def process_step(sid):
    """Run one checkpointed step; True when the task is left pending with more work."""
    job=claim(sid)
    if not job: return
    try:
        with get_conn() as conn:
            v=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(job['version_id'],))
            parsing.bound_run(conn,v,job['parse_run_id'])
            if v.get('source_kind')=='mda_medcase':
                # Defensive guard: snapshot directories never use advance/call_model.
                raise ValueError('SNAPSHOT_STRUCTURE_JOB_UNSUPPORTED')
            ready,digest,rows=manifest(conn,job['parse_run_id'])
            if not ready or digest!=job['input_hash']:
                schedule(conn,v)
                conn.commit()
                return
            if unreadable_pages(rows): raise ValueError('STRUCTURE_NO_READABLE_PAGES')
            policy=parsing.processing_policy(conn)
            if job['artifact_path']:
                snapshot=read_artifact(job); artifact=None
            else:
                snapshot=load_input(conn,v)
                if snapshot['input_hash']!=job['input_hash']: raise ValueError('STRUCTURE_INPUT_CHANGED')
                root= parse_run_dir(v['document_id'],job['parse_run_id'])/'patient-structure'
                artifact=parsing._artifact(root,snapshot)
            state=json.loads(job['state_json'])
            if 'jobs' not in state or state.get('ruleset')!=structure.RULESET:
                state=structure.initial_state(snapshot['units'],snapshot['roles'],
                                              prior=prior_publication(conn,job['version_id'],job['parse_run_id']))
        state=structure.advance(state,snapshot['units'],job['version_id'],policy,call_model)
        return publish(job,state,artifact) and not state.get('complete')
    except Exception as exc:
        # Do not persist provider exceptions or patient text; only known local codes.
        allowed={'MODEL_MOCK_REJECTED','MODEL_FALLBACK_REJECTED','MODEL_NOT_AUTHORIZED',
                 'PATIENT_RECORD_QWEN_NOT_REGISTERED','PATIENT_RECORD_QWEN_AMBIGUOUS','PATIENT_RECORD_MODEL_MISMATCH',
                 'STRUCTURE_INPUT_CHANGED','STRUCTURE_NO_READABLE_PAGES',
                 'STRUCTURE_COVERAGE_INVALID','STRUCTURE_RAW_COVERAGE_INVALID','PAGE_ARTIFACT_MISSING_OR_CORRUPT',
                 'STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT'}
        from app.core.forbidden_models import ForbiddenModelError
        error='FORBIDDEN_MODEL_CONFIGURATION' if isinstance(exc,ForbiddenModelError) else str(exc) if str(exc) in allowed else 'STRUCTURE_STEP_FAILED'
        with get_conn() as conn:
            execute(conn,"""UPDATE patient_record_structures SET status=%s,error_code=%s,lease_token=NULL,updated_at=%s
                WHERE structure_id=%s AND status='running' AND lease_token=%s AND lease_until>%s""",
                ('failed' if job['attempts']>=3 or error!='STRUCTURE_STEP_FAILED' else 'pending',error,
                 utc_now_iso(),sid,job['lease_token'],time.time()))
            conn.commit()
            from app.services.patient_record_sourceqa_jobs import schedule_terminal
            schedule_terminal(conn,job['version_id'])


def process_steps(sid,budget=STEP_BUDGET_SECONDS):
    deadline=time.monotonic()+budget
    while process_step(sid) and time.monotonic()<deadline: pass


def retry_structure(conn,sid):
    execute(conn,"""UPDATE patient_record_structures SET status='pending',attempts=0,error_code=NULL,updated_at=%s
        WHERE structure_id=%s AND status='failed'""",(utc_now_iso(),sid))


def current_row(conn,version_id,run):
    """Current input's task, including unfinished/superseded rows for recovery."""
    ready,digest,_=manifest(conn,run)
    if not ready: return None
    return fetch_one(conn,'SELECT * FROM patient_record_structures WHERE version_id=%s AND parse_run_id=%s AND input_hash=%s',
                     (version_id,run,digest))


def readable_row(conn,version_id,run):
    """Serve one complete publication until its replacement commits."""
    row=current_row(conn,version_id,run)
    if row and row['status']=='complete': return row
    return fetch_one(conn,"""SELECT * FROM patient_record_structures
        WHERE version_id=%s AND parse_run_id=%s AND status='complete'
        ORDER BY updated_at DESC,created_at DESC,structure_id DESC LIMIT 1""",(version_id,run))


def progress(conn,run):
    v=fetch_one(conn,'SELECT version_id FROM encounter_versions WHERE parse_run_id=%s',(run,))
    row=current_row(conn,v['version_id'],run) if v else None
    if not row: return {'status':'waiting','label':'整理文书目录','completed_windows':0,'total_windows':0}
    state=json.loads(row['state_json'])
    return {'status':row['status'],'label':'整理文书目录','error_code':row['error_code'],
            'completed_windows':state.get('cursor',0),'total_windows':len(state.get('jobs',[])),
            'typed_documents':state.get('type_cursor',0),'total_documents':len(state.get('nodes') or []),
            'phase':'types' if state.get('nodes') is not None else 'boundaries'}


def directory(conn,version,run,*,include_display=False):
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import snapshot_directory
        if run['parse_status']!='success':
            return {'items':[],'total':0,'coverage':None,'document_structure':{'status':'waiting'}}
        return snapshot_directory(conn,version,include_display=include_display)
    row=readable_row(conn,version['version_id'],run['parse_run_id'])
    if not row:
        return {'items':[],'total':0,'coverage':None,'document_structure':progress(conn,run['parse_run_id'])}
    read_artifact(row)
    result=json.loads(row['result_json'])
    state=progress(conn,run['parse_run_id'])
    rebuilding=state['status']!='complete'
    return {**result,'structure_id':row['structure_id'],'total':len(result['items']),
            'document_structure':{**state,'status':'complete','rebuilding':rebuilding}}


def document_content(conn,version,run,document_id):
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import load_snapshot,snapshot_directory
        from app.services.patient_record_reading import snapshot_reading_view
        snap=load_snapshot(conn,version); directory=snapshot_directory(conn,version,snap)
        node=next((n for n in directory['items'] if n['document_id']==document_id),None)
        if not node: raise LookupError('PATIENT_DOCUMENT_NOT_FOUND')
        lookup={u['unit_id']:u for u in snap['units']}
        return snapshot_reading_view(version,snap,[lookup[uid] for uid in node['unit_ids']],node)
    sid,sep,index=document_id.partition(':')
    row=fetch_one(conn,"""SELECT * FROM patient_record_structures WHERE structure_id=%s AND version_id=%s
        AND parse_run_id=%s AND status='complete'""",(sid,version['version_id'],run['parse_run_id']))
    if not row or not sep: raise LookupError('PATIENT_DOCUMENT_NOT_FOUND')
    result=json.loads(row['result_json'])
    node=next((n for n in result['items'] if n['document_id']==document_id),None)
    if not node: raise LookupError('PATIENT_DOCUMENT_NOT_FOUND')
    snapshot=read_artifact(row)
    lookup={u['unit_id']:u for u in snapshot['units']}
    return {'document':node,'units':[lookup[uid] for uid in node['unit_ids']],
            'failed_pages':[p for p in result['failed_pages'] if node['start_page']<=p<=node['end_page']]}


async def run_structure(ctx,sid):
    await jobs.run_child(process_steps,(sid,),seconds=ctx.get('record_job_seconds',parsing.JOB_SECONDS))


async def dispatch(ctx):
    try:
        await jobs.enqueue_scan(ctx,pending_versions,cursor='structure_versions_after',key='version_id',
            function='run_schedule_structure',queue=parsing.QUEUE,prefix='patient-structure-schedule:')
        await jobs.enqueue_scan(ctx,pending,cursor='structures_after',key='structure_id',
            function='run_structure',queue=parsing.QUEUE,prefix='patient-structure:')
    except UndefinedTable: return


def main():
    import argparse
    ap=argparse.ArgumentParser(description='Run real Qwen structure windows for an existing isolated upload; no OCR.')
    group=ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--version-id'); group.add_argument('--parse-run-id')
    ap.add_argument('--out',required=True); ap.add_argument('--retry',action='store_true')
    args=ap.parse_args()
    with get_conn() as conn:
        versions=fetch_all(conn,'SELECT * FROM encounter_versions WHERE '+('version_id=%s' if args.version_id else 'parse_run_id=%s'),
                           (args.version_id or args.parse_run_id,))
        if len(versions)!=1: raise SystemExit('Exactly one upload version is required')
        v=versions[0]
        fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(v['parse_run_id'],))
        sid=schedule(conn,v)
        if not sid: raise SystemExit('M2 pages not terminal')
        if args.retry: retry_structure(conn,sid)
        conn.commit()
    while True:
        process_step(sid)
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,))
            if row['status']=='complete':
                result={'version_id':v['version_id'],'parse_run_id':v['parse_run_id'],**json.loads(row['result_json'])}
                Path(args.out).write_text(json.dumps(result,ensure_ascii=False,indent=2))
                return
            if row['status'] not in {'pending'}: raise SystemExit(row['error_code'] or row['status'])


if __name__=='__main__': main()
