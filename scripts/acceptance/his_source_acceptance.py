#!/usr/bin/env python3
"""Read-only local replay. Only aggregate counts and closed error codes leave this process.

Private imports-file: {"samples":[{"original_path":...,"raw_path":...,
"version_id":...,"parse_run_id":...,"snapshot_sha256":...,"units_path":...,
"medications_path":...}]}. Paths/keys stay outside the repository.
A sample can use --api-base/--token-file GET instead of units_path/original_path.
run-selection-file: {"runs":[{"result_path":...,"actual_sources_path":...}]};
results are captured existing runs, never created here. PDF selection: {"samples":
[{"path":...,"sha256":...,"page":1,"png_sha256":...,"replay_path":...,
"replay_sha256":...}]}. Exact hashes must be captured independently beforehand.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlparse, quote

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))


def read_json(path):
    return json.loads(Path(path).expanduser().read_text())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_snapshot(original, raw, version, units=None):
    from app.schemas.patient_record_snapshots import SnapshotPayload
    from app.services.patient_record_snapshots import build_units,normalize_payload
    payload=SnapshotPayload.model_validate(original) if 'source' in original else normalize_payload(original,'unknown','unknown')
    if payload.raw!=raw: raise ValueError('ORIGINAL_RAW_MISMATCH')
    rebuilt=build_units(payload,version)
    if units is not None:
        actual={u['unit_id']:u for u in units}
        if len(actual)!=len(rebuilt):raise ValueError('UNIT_COUNT_MISMATCH')
        for u in rebuilt:
            v=actual.get(u['unit_id'])
            if not v or v['full_text']!=u['full_text'] or any(v['source']['locator'].get(k)!=x for k,x in u['source']['locator'].items()):
                raise ValueError('UNIT_TEXT_OR_LOCATOR_MISMATCH')
    count=0
    for d in payload.data:
        selected=[u for u in rebuilt if u['source']['locator']['detail_id']==d['id']]
        if ''.join(u['full_text'] for u in selected)!=d['data_content']:raise ValueError('DETAIL_TEXT_MISMATCH')
        count+=len(selected)
    return payload,rebuilt,dict(details=len(payload.data),units=count,empty_details=sum(not d['data_content'] for d in payload.data))


def verify_medications(payload, units, version, saved=None):
    from app.services.patient_record_snapshots import build_manifest,build_directory,digest
    from app.services.patient_record_his_mapping import MAPPING_VERSION
    from app.services.patient_record_medication_service import compute_medication_list
    from app.services.patient_record_medication_projection import catalog_from_text
    directory=build_directory(payload,version,units,'acceptance')
    manifest=build_manifest(payload,version,units);owners={u:d['document_id'] for d in directory['items'] for u in d['unit_ids']}
    for u in units:u['source']['locator'].update(manifest_sha256=digest(manifest),record_document_id=owners[u['unit_id']],json_pointer=None)
    resources=ROOT/'backend/app/retrieval/linearrag/resources'
    catalog=catalog_from_text((resources/'drug_names.txt').read_text(),(resources/'drug_aliases.txt').read_text())
    frozen=dict(**version,source_kind='mda_medcase',structure_id='acceptance',generation_id='acceptance',encounter_id='acceptance',
        units=units,documents=directory['items'],details=payload.data,source_manifest=manifest,manifest_ref=digest(manifest),expected_detail_count=len(payload.data),mapping_version=MAPPING_VERSION,processing_mode='readable_only',failed_pages=[],facts=[])
    result=compute_medication_list(frozen,catalog)
    if result['coverage']['silent_dropping'] or len(result['detail_decisions'])!=len(payload.data):raise ValueError('MEDICATION_COVERAGE_MISMATCH')
    if saved is not None:
        # Ignore runtime IDs/time, compare the literal semantic fields and source detail/intervals.
        def projection(value):
            fields=('name','dose','unit','route','frequency','start_time','stop_time','classification','source_role')
            return sorted(json.dumps({**{k:r.get(k) for k in fields},'sources':[{k:s.get(k) for k in ('detail_id','char_start','char_end','raw_only')} for s in r['sources']]},sort_keys=True,ensure_ascii=False)
                for b in ('items','unresolved_items','excluded_items') for r in value[b])
        if projection(saved)!=projection(result):raise ValueError('MEDICATION_FIELDS_MISMATCH')
    return {k:result['coverage'][k] for k in ('base_medication_count','daily_medication_count','silent_dropping')}


def verify_replay(result,actual):
    from app.services.patient_record_qa_evidence import valid_subset
    sources={r['source_ref']:r for r in actual}
    refs=[]
    def walk(v):
        if isinstance(v,dict):
            if v.get('source_ref'):refs.append(v)
            for x in v.values():walk(x)
        elif isinstance(v,list):
            for x in v:walk(x)
    walk(result)
    if not refs:raise ValueError('RUN_HAS_NO_CITATIONS')
    for claim in refs:
        record=sources.get(claim['source_ref'])
        if not record or not record.get('actually_sent') or not valid_subset(record,claim,qa_run_id=record.get('qa_run_id'),user_id=record.get('returned_to'),general_run_id=record.get('general_run_id')):
            raise ValueError('RUN_CITATION_NOT_ACTUALLY_DELIVERED')
        if record.get('source_kind')=='mda_medcase':
            from app.services.patient_record_runtime_source import replay_url
            locs=record.get('locators') or [record.get('locator')]
            if not all(locs) or record.get('original_source_urls')!=list(dict.fromkeys(replay_url(l) for l in locs)):
                raise ValueError('RUN_REPLAY_URL_MISMATCH')
    return dict(citations=len(refs))


def pdf_replay(sample):
    import fitz
    data=Path(sample['path']).expanduser().read_bytes()
    if sha(data)!=sample['sha256']:raise ValueError('PDF_HASH_MISMATCH')
    with fitz.open(stream=data,filetype='pdf') as doc:
        png=doc[sample.get('page',1)-1].get_pixmap(matrix=fitz.Matrix(2,2),alpha=False).tobytes('png')
        if sha(png)!=sample['png_sha256']:raise ValueError('PDF_PNG_MISMATCH')
        pages=len(doc)
    if sha(Path(sample['replay_path']).expanduser().read_bytes())!=sample['replay_sha256']:raise ValueError('PDF_CAPTURE_MISMATCH')
    return dict(pages=pages,png_sha256=sha(png),capture_verified=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ('imports-file','run-selection-file','pdf-selection-file','api-base','token-file','output-dir'):p.add_argument('--'+flag)
    for flag in ('verify-data','verify-runs','verify-pdf-replay'):p.add_argument('--'+flag,action='store_true')
    args=p.parse_args(argv);results=[];errors=[]
    try:
        if not (args.verify_data or args.verify_runs or args.verify_pdf_replay):raise ValueError('VERIFICATION_ACTION_REQUIRED')
        client=None
        if args.api_base:
            url=urlparse(args.api_base)
            if url.hostname not in ('127.0.0.1','localhost','::1'):raise ValueError('LOCAL_READONLY_API_REQUIRED')
            import httpx
            client=httpx.Client(base_url=args.api_base,headers={'Authorization':'Bearer '+Path(args.token_file).read_text().strip()},timeout=60,follow_redirects=False)
        if args.verify_data:
            for i,item in enumerate(read_json(args.imports_file)['samples'],1):
                version={k:item[k] for k in ('version_id','parse_run_id')};version['file_sha256']=item['snapshot_sha256']
                original=Path(item['original_path']).read_bytes() if item.get('original_path') else client.get('/api/v1/patient-records/versions/'+quote(item['version_id'],safe='')+'/original').raise_for_status().content
                if sha(original)!=item['snapshot_sha256']:raise ValueError('SNAPSHOT_HASH_MISMATCH')
                payload,units,counts=verify_snapshot(json.loads(original),read_json(item['raw_path']),version,read_json(item['units_path']) if item.get('units_path') else None)
                if not item.get('units_path'):
                    if not client:raise ValueError('DELIVERED_UNITS_REQUIRED')
                    actual=[]
                    for unit in units:
                        content=client.get('/api/v1/patient-records/versions/'+quote(item['version_id'],safe='')+'/units/'+quote(unit['unit_id'],safe='')+'/content').raise_for_status().json()['data']
                        actual.extend(content['units'])
                    verify_snapshot(json.loads(original),read_json(item['raw_path']),version,actual)
                meds=verify_medications(payload,units,version,read_json(item['medications_path']) if item.get('medications_path') else None)
                results.append(dict(sample=i,**counts,**meds,kind='snapshot'))
        if args.verify_runs:
            for i,r in enumerate(read_json(args.run_selection_file)['runs'],1):results.append(dict(sample=i,kind='run',**verify_replay(read_json(r['result_path']),read_json(r['actual_sources_path']))))
        if args.verify_pdf_replay:
            for i,s in enumerate(read_json(args.pdf_selection_file)['samples'],1):results.append(dict(sample=i,kind='pdf',**pdf_replay(s)))
        if client:client.close()
    except Exception as exc:
        codes={'ORIGINAL_RAW_MISMATCH','UNIT_COUNT_MISMATCH','UNIT_TEXT_OR_LOCATOR_MISMATCH','DETAIL_TEXT_MISMATCH','MEDICATION_COVERAGE_MISMATCH','MEDICATION_FIELDS_MISMATCH','RUN_HAS_NO_CITATIONS','RUN_CITATION_NOT_ACTUALLY_DELIVERED','RUN_REPLAY_URL_MISMATCH','PDF_HASH_MISMATCH','PDF_PNG_MISMATCH','PDF_CAPTURE_MISMATCH','VERIFICATION_ACTION_REQUIRED','LOCAL_READONLY_API_REQUIRED','SNAPSHOT_HASH_MISMATCH','DELIVERED_UNITS_REQUIRED'}
        errors.append(str(exc) if isinstance(exc,ValueError) and str(exc) in codes else 'VERIFICATION_INPUT_OR_READ_FAILED')
    output=dict(status='passed' if not errors else 'failed',samples=results,errors=errors)
    if args.output_dir:
        root=Path(args.output_dir).expanduser().resolve()
        if root.is_relative_to(ROOT):
            print(json.dumps(dict(status='failed',errors=['PRIVATE_OUTPUT_REQUIRED'])));return 1
        root.mkdir(mode=0o700,parents=True,exist_ok=True);(root/'summary.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(output,ensure_ascii=False));return int(bool(errors))

if __name__=='__main__':raise SystemExit(main())
