#!/usr/bin/env python3
"""List/estimate by default. Explicit exact-ID batches enqueue receipts, never models."""
import argparse
import json
from datetime import datetime
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))


def exact_id(value):
    try: uuid.UUID(value)
    except ValueError: raise argparse.ArgumentTypeError('full UUID required') from None
    return value


def inventory(conn, version_ids=()):
    from app.core.database import fetch_all
    rows=fetch_all(conn,"""SELECT v.version_id,v.parse_run_id,g.generation_id AS old_generation_id,
        g.structure_id AS old_structure_id,s.structure_id AS target_structure_id,
        (SELECT count(*) FROM document_parse_pages p WHERE p.parse_run_id=v.parse_run_id) AS pages,
        g.created_at,g.updated_at,
        (SELECT COALESCE(sum(jsonb_array_length(COALESCE(w.result_json::jsonb->'audits','[]'::jsonb))),0)
            FROM encounter_fact_work_items w WHERE w.generation_id=g.generation_id) AS retained_call_receipts
        FROM encounter_versions v JOIN encounter_fact_generations g ON g.generation_id=v.current_fact_generation_id
        JOIN patient_record_structures old ON old.structure_id=g.structure_id AND old.status='superseded'
        JOIN patient_record_structures s ON s.version_id=v.version_id AND s.parse_run_id=v.parse_run_id AND s.status='complete'
        WHERE v.status='active' AND g.status='published' AND g.version_id=v.version_id AND g.parse_run_id=v.parse_run_id
        AND g.structure_id<>s.structure_id"""+(' AND v.version_id=ANY(%s)' if version_ids else '')+
        ' ORDER BY v.version_id', (list(version_ids),) if version_ids else ())
    for row in rows:
        try: seconds=max(0,(datetime.fromisoformat(row.pop('updated_at'))-datetime.fromisoformat(row.pop('created_at'))).total_seconds())
        except (ValueError,TypeError):seconds=0;row.pop('updated_at',None);row.pop('created_at',None)
        row['historical_wall_seconds']=round(seconds)
        row['estimated_wall_minutes']=[max(1, int((seconds+59)//60)),max(1,int((2*seconds+59)//60))]
        count=int(row['retained_call_receipts']);row['retained_call_receipts']=count
        row['estimated_call_receipts']=[count,2*count]
    return rows


def owned(conn, version_ids, batch_id):
    from app.core.database import fetch_all
    from app.services import patient_record_fact_maintenance as m
    rows=fetch_all(conn,"""SELECT state_json::jsonb->'facts_maintenance' AS receipt FROM patient_record_structures
        WHERE version_id=ANY(%s) AND state_json::jsonb->'facts_maintenance'->>'origin'=%s
        AND state_json::jsonb->'facts_maintenance'->>'batch_id'=%s ORDER BY version_id""",
        (list(version_ids),m.OPS,batch_id))
    result=[]
    for row in rows:
        receipt=row['receipt']
        # status reflects terminal worker failures, including an interrupted lease.
        from app.core.database import fetch_one
        generation=fetch_one(conn,'SELECT status,error_code FROM encounter_fact_generations WHERE generation_id=%s', (receipt.get('generation_id'),))
        result.append({**receipt,**({'generation_status':generation['status'],'error_code':generation['error_code']} if generation else {})})
    return result


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group()
    for name in ('execute','status','cancel','resume'):mode.add_argument('--'+name,action='store_true')
    ap.add_argument('--version',action='append',type=exact_id,default=[],help='exact approved version UUID; repeat per batch')
    ap.add_argument('--batch-id',type=exact_id,help='operator-chosen UUID; reuse for this batch only')
    args=ap.parse_args(argv)
    action=next((name for name in ('execute','status','cancel','resume') if getattr(args,name)),None)
    if action and (not args.version or not args.batch_id):ap.error('explicit --version whitelist and --batch-id required')
    from app.core.database import get_conn, fetch_one
    from app.services import patient_record_fact_maintenance as m
    versions=list(dict.fromkeys(args.version))
    if action in (None,'status'):
        with get_conn() as conn:
            conn.execute('BEGIN READ ONLY')
            conn.execute("SET LOCAL statement_timeout='45s'")
            rows=owned(conn,versions,args.batch_id) if action else inventory(conn,versions)
            print(json.dumps(dict(count=len(rows),items=rows),ensure_ascii=True));conn.rollback()
        return
    # One version per transaction; stop submission at the first changed/failed
    # precondition. No loop invokes an extractor or changes shared worker limits.
    for vid in versions:
        with get_conn() as conn:
            conn.execute("SET LOCAL statement_timeout='45s'")
            if action=='execute':
                rows=inventory(conn,[vid])
                if len(rows)!=1:raise ValueError('FACT_MAINTENANCE_INPUT_CHANGED')
                row=rows[0]
                receipt=m.register(conn,vid,row['parse_run_id'],row['target_structure_id'],origin=m.OPS,batch_id=args.batch_id)
                if not receipt or receipt['origin']!=m.OPS or receipt.get('batch_id')!=args.batch_id:
                    raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
            else:
                rows=owned(conn,[vid],args.batch_id)
                if len(rows)!=1:raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
                receipt=m.control(conn,vid,rows[0]['request_id'],action=action,batch_id=args.batch_id)
            conn.commit();print(json.dumps(receipt,ensure_ascii=True))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Do not print arbitrary DB/provider exception bodies (may contain data).
        code=str(exc)
        print(json.dumps({'error':code if code.startswith('FACT_MAINTENANCE_') and code.replace('_','').isalnum() else 'FACT_MAINTENANCE_OPERATION_FAILED'}),file=sys.stderr)
        raise SystemExit(1)
