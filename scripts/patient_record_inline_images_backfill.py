"""Claude-operated metadata-only backfill. Explicit DSN; no settings/.env/OCR/LLM.

Default is read-only preview. Apply changes content_json annotations and the page
hint only, preserving original artifacts, text, native responses and M4 inputs.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path

import fitz
from app.services.patient_record_inline_images import detect, VERSION
from app.services.patient_record_reading import page_reading_view


def file_hash(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def plan_page(pdf_page, transcript, units, signals):
    """Pure transform shared by dry-run/apply and offline regression tests."""
    before=page_reading_view(transcript,units)['units']
    scan=(transcript.get('page_kind')=='scan' or transcript.get('recognition_method')=='ocr' or
          any(s.get('code')=='native_layout' and (s.get('value') or {}).get('image_coverage',0)>=.95 for s in signals))
    blocks=transcript.get('blocks',[])
    mapping=detect(pdf_page,blocks,scan=scan,tables=transcript.get('tables',[]))
    output=copy.deepcopy(units)
    attached=set()
    for unit in output:
        source=unit.get('source') or {}
        if source.get('method')!='text_layer' or source.get('collection')!='blocks':continue
        index=source['index'];expected=blocks[index]
        if unit['full_text']!=expected.get('text','') or unit['content'].get('bbox')!=expected.get('bbox'):
            raise ValueError('NATIVE_UNIT_ARTIFACT_MISMATCH')
        unit['content'].pop('inline_images',None)
        if mapping.get(index):
            unit['content']['inline_images']=mapping[index];attached.add(index)
    if set(mapping)!=attached:raise ValueError('INLINE_IMAGE_UNIT_MISSING')
    after=page_reading_view(transcript,output)['units']
    if before!=after:raise ValueError('M4_INPUT_CHANGED')
    new_signals=[s for s in signals if s.get('code')!='inline_handwriting']
    if any(m['kind']=='handwriting_inline' for values in mapping.values() for m in values):
        new_signals.append(dict(code='inline_handwriting',value=True,triggered=True,
            reason='本页含手写内容，关键内容请看原页',severity='info',rule_version=VERSION,affects_grade=False))
    return output,new_signals


def backfill(conn, version_id, original, *, apply=False):
    lock=' FOR UPDATE' if apply else ''
    version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s'+lock,(version_id,)).fetchone()
    if not version or version['status']!='active':raise ValueError('ACTIVE_VERSION_REQUIRED')
    run_id=version['parse_run_id']
    run=conn.execute('SELECT * FROM document_parse_runs WHERE parse_run_id=%s'+lock,(run_id,)).fetchone()
    if not run or run['parse_strategy']!='complete_transcription':raise ValueError('COMPLETE_TRANSCRIPTION_REQUIRED')
    if (file_hash(original)!=run['source_file_sha256'] or version['file_sha256']!=run['source_file_sha256']
            or version['document_id']!=run['source_document_id'] or version['file_id']!=run['source_file_id']):
        raise ValueError('ORIGINAL_BINDING_MISMATCH')
    rows=conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no'+lock,(run_id,)).fetchall()
    if any(r['status'] not in ('success','low_confidence','suspected_blank','failed') for r in rows):
        raise ValueError('PARSE_RUN_NOT_TERMINAL')
    results=[];changed=False
    with fitz.open(original) as pdf:
        if [r['page_no'] for r in rows]!=list(range(1,len(pdf)+1)):raise ValueError('PAGE_MEMBERSHIP_MISMATCH')
        for row in rows:
            n=row['page_no']
            if not row['artifact_path']:
                results.append(dict(page=n,skipped='no_artifact'));continue
            if file_hash(row['artifact_path'])!=row['artifact_sha256']:raise ValueError('ARTIFACT_HASH_MISMATCH')
            transcript=json.loads(Path(row['artifact_path']).read_text())
            if transcript['page_no']!=n or transcript['file_hash']!=run['source_file_sha256']:raise ValueError('PAGE_SOURCE_MISMATCH')
            stored=conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s AND page_no=%s ORDER BY order_index,unit_id'+lock,(run_id,n)).fetchall()
            units=[]
            for u in stored:
                value={k:v for k,v in u.items() if not k.endswith('_json')}
                value.update({k[:-5]:json.loads(v) if v is not None else None for k,v in u.items() if k.endswith('_json')})
                units.append(value)
            signals=json.loads(row['quality_signals_json'])
            planned,new_signals=plan_page(pdf[n-1],transcript,units,signals)
            count=0;modified=False
            for old,new in zip(units,planned):
                count+=len(new['content'].get('inline_images',[]))
                if old['content']!=new['content']:
                    modified=True
                    if apply:conn.execute('UPDATE document_content_units SET content_json=%s WHERE parse_run_id=%s AND unit_id=%s',
                        (json.dumps(new['content'],ensure_ascii=False),run_id,new['unit_id']))
            if signals!=new_signals:
                modified=True
                if apply:conn.execute('UPDATE document_parse_pages SET quality_signals_json=%s WHERE parse_run_id=%s AND page_no=%s',
                    (json.dumps(new_signals,ensure_ascii=False),run_id,n))
            changed|=modified
            results.append(dict(page=n,images=count,changed=modified,m4_input_identical=True))
    if apply and changed:
        exists=conn.execute("SELECT to_regclass('patient_record_sourceqa_indexes') AS name").fetchone()
        if exists['name']:conn.execute('DELETE FROM patient_record_sourceqa_indexes WHERE version_id=%s',(version_id,))
    return dict(version_id=version_id,parse_run_id=run_id,applied=apply,changed=changed,pages=results,
                original_artifacts_unchanged=True,m4_input_identical=True,index_rebuild_required=changed)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn',required=True)
    parser.add_argument('--version-id',required=True)
    parser.add_argument('--original',required=True,type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(args.dsn,row_factory=dict_row) as conn:
        if not args.apply:conn.read_only=True
        result=backfill(conn,args.version_id,args.original,apply=args.apply)
        if not args.apply:conn.rollback()
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
