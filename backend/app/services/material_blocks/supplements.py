"""Run-local role adapters. No OCR, KB binding or record-centre mutation."""
import csv
import hashlib
import json
from pathlib import Path
from fastapi import HTTPException
from app.core.database import fetch_one, fetch_all, loads_json
from app.core.storage import require_local_path
from app.schemas.skill_runs import SupplementaryFileInput
from app.services.patient_record_output_budget import encoded, size
from app.services.patient_record_run_context import load_user, host_user
from app.services.patient_record_processing import file_hash

PRIVATE_KEY = '_supplement_materials'
MAX_CHARS = 8000
IDENTITY_HEADERS = frozenset(('姓名', '患者姓名', '病人姓名', '患者', '病人', '住院号', '患者编号',
    '病人编号', '病案号', '身份证号', 'patient_id', 'patient_name', 'patient'))


def public_projection(value):
    """Defence in depth for all generic trace/event projections, including fallback."""
    if isinstance(value, dict):
        if value.get('step') == 'patient_record_result_contract' and value.get('supplement_file_ids'):
            return {k: public_projection(v) for k, v in value.items()
                    if k not in ('facts', 'issues', 'conflicts')}
        return {k: public_projection(v) for k, v in value.items() if k != PRIVATE_KEY}
    if isinstance(value, list):
        return [public_projection(v) for v in value]
    return value


def readable_file(conn, file_id, user, *, lock=False, verify_content=True):
    from app.services.library_file_service import _visibility_where
    sql, params = _visibility_where(conn, user_id=user.user_id, is_admin=user.role == 'admin')
    row = fetch_one(conn, f'''SELECT f.* FROM files f WHERE f.file_id=%s AND {sql}
        AND COALESCE(f.source_channel,'') NOT IN ('sentinel','external_facade','patient_record_snapshot')
        {'FOR SHARE OF f' if lock else ''}''', (file_id, *params))
    if not row:
        raise HTTPException(403, 'SUPPLEMENT_FILE_ACCESS_DENIED')
    if row.get('source_channel') == 'patient_record_upload':
        from app.services.patient_record_access import version
        v = fetch_one(conn, 'SELECT version_id FROM encounter_versions WHERE file_id=%s', (file_id,))
        if not v:
            raise HTTPException(403, 'SUPPLEMENT_FILE_ACCESS_DENIED')
        selected = version(conn, v['version_id'], user)
        if selected['status'] != 'active': raise ValueError('SUPPLEMENT_FILE_EXPIRED')
    if row.get('lifecycle_status') != 'active':
        raise ValueError('SUPPLEMENT_FILE_EXPIRED')
    if not verify_content:
        return dict(row), None
    try:
        path = require_local_path(row)
        if file_hash(path) != row['file_sha256']:
            raise ValueError('SUPPLEMENT_FILE_HASH_CHANGED')
    except OSError as exc:
        raise ValueError('SUPPLEMENT_FILE_UNAVAILABLE') from exc
    return dict(row), path


def table_rows(path):
    """Same deterministic readers as ingest, with physical coordinates retained."""
    suffix = path.suffix.lower()
    if suffix in ('.csv', '.tsv'):
        with path.open(encoding='utf-8-sig', newline='') as handle:
            for n, values in enumerate(csv.reader(handle, delimiter='\t' if suffix == '.tsv' else ','), 1):
                yield 'CSV', n, [str(v) for v in values]
    else:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
        try:
            for sheet in book:
                for n, values in enumerate(sheet.iter_rows(values_only=True), 1):
                    yield sheet.title, n, ['' if v is None else str(v) for v in values]
        finally:
            book.close()


def table_manifest(path, patient_data):
    sheets = {}; headers = {}; identities = {}
    for sheet, row, values in table_rows(path):
        if row > 100000 or len(values) > 1000:
            raise ValueError('SUPPLEMENT_TABLE_TOO_LARGE')
        sheets[sheet] = dict(sheet=sheet, rows=row, columns=max(len(values), sheets.get(sheet, {}).get('columns', 0)))
        if sheet not in headers and any(values):
            headers[sheet] = [(i, v.strip().lower()) for i,v in enumerate(values) if v.strip().lower() in IDENTITY_HEADERS]
            continue
        if patient_data:
            for i, header in headers.get(sheet, []):
                value = values[i].strip() if i < len(values) else ''
                if value:
                    seen = identities.setdefault(header, set()); seen.add(value)
                    if len(seen) > 1:
                        raise ValueError('SUPPLEMENT_MULTI_PATIENT_TABLE')
    return list(sheets.values())


def parse_location(conn, row):
    v = fetch_one(conn, 'SELECT document_id,parse_run_id FROM encounter_versions WHERE file_id=%s', (row['file_id'],))
    kb = fetch_one(conn, 'SELECT doc_id,active_parse_run_id FROM kb_documents WHERE source_file_id=%s', (row['file_id'],))
    parse_id = v.get('parse_run_id') if v else (kb or {}).get('active_parse_run_id')
    if not parse_id:
        return dict(parse_run_id=None, pages=[])
    run = fetch_one(conn, 'SELECT * FROM document_parse_runs WHERE parse_run_id=%s', (parse_id,))
    if not run or run['source_file_id'] != row['file_id'] or run['source_file_sha256'] != row['file_sha256']:
        raise ValueError('SUPPLEMENT_PARSE_IDENTITY_CHANGED')
    pages = fetch_all(conn, '''SELECT page_no,status,artifact_path,artifact_sha256 FROM document_parse_pages
        WHERE parse_run_id=%s ORDER BY page_no''', (parse_id,))
    # Knowledge PDF uses the canonical immutable IR rather than page artifacts.
    return dict(parse_run_id=parse_id, document_ir_hash=run.get('document_ir_hash'),
                artifact_paths=loads_json(run.get('artifact_paths_json'), {}), pages=[dict(p) for p in pages])


def freeze_files(conn, raw, *, user_id, encounter, lock=True):
    if not raw:
        return []
    if not encounter:
        raise ValueError('SUPPLEMENT_ENCOUNTER_REQUIRED')
    if not isinstance(raw, list) or len(raw) > 3:
        raise ValueError('SUPPLEMENT_MAX_THREE_FILES')
    user = load_user(conn, user_id); frozen = []; seen = set()
    for value in raw:
        item = SupplementaryFileInput.model_validate(value).model_dump(exclude_none=True)
        if item['file_id'] in seen:
            raise ValueError('SUPPLEMENT_DUPLICATE_FILE')
        seen.add(item['file_id'])
        row, path = readable_file(conn, item['file_id'], user, lock=lock)
        suffix = Path(row['original_name']).suffix.lower()
        if suffix not in ('.pdf', '.xlsx', '.csv', '.tsv'):
            raise ValueError('SUPPLEMENT_FILE_TYPE_UNSUPPORTED')
        location = (dict(kind='table', sheets=table_manifest(path, item['role'] == 'patient_data'))
                    if suffix != '.pdf' else dict(kind='pdf', **parse_location(conn, row)))
        frozen.append({**item, 'file_sha256':row['file_sha256'], 'original_name':row['original_name'],
                       'location':location})
    return frozen


def frozen_inputs(conn, run_id):
    if conn is None: return []
    row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    return (loads_json((row or {}).get('inputs_json'), {}) or {}).get('supplementary_files', [])


def revalidate(conn, frozen, user):
    row, path = readable_file(conn, frozen['file_id'], user)
    if row['file_sha256'] != frozen['file_sha256']:
        raise ValueError('SUPPLEMENT_FILE_HASH_CHANGED')
    if frozen['location']['kind'] == 'pdf' and parse_location(conn, row) != {k:v for k,v in frozen['location'].items() if k != 'kind'}:
        raise ValueError('SUPPLEMENT_PARSE_IDENTITY_CHANGED')
    if frozen['location']['kind'] == 'pdf':
        for page in frozen['location']['pages']:
            if page['artifact_path'] and file_hash(Path(page['artifact_path'])) != page['artifact_sha256']:
                raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
    return row, path


def pdf_units(conn, frozen):
    location = frozen['location']
    for page in location['pages']:
        if page['status'] not in ('success', 'low_confidence', 'suspected_blank') or not page['artifact_path']:
            continue
        path = Path(page['artifact_path'])
        if file_hash(path) != page['artifact_sha256']:
            raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
        payload = json.loads(path.read_text())
        for i, unit in enumerate(payload.get('blocks') or []):
            text = unit.get('text') or ''
            if text:
                yield dict(page_no=page['page_no'], unit_id=unit.get('unit_id') or str(i),
                           quality=unit.get('quality') or payload.get('quality_grade')), text
    if location['pages'] or not location.get('document_ir_hash'):
        return
    from app.services.document_ir_repository_service import load_document_ir
    loaded = load_document_ir(conn, location['parse_run_id'])
    ir = loaded['document_ir']
    if ir.get('ir_hash') != location['document_ir_hash']:
        raise ValueError('SUPPLEMENT_PAGE_HASH_CHANGED')
    for block in ir.get('blocks', []):
        source = block.get('source_ref') or {}
        page = block.get('page_no') or source.get('page_no')
        text = block.get('text') or ''
        if type(page) is int and text:
            yield dict(page_no=page, unit_id=block['block_id'], quality=block.get('quality') or 'parsed'), text


def units(conn, frozen, path):
    if frozen['location']['kind'] == 'pdf':
        yield from pdf_units(conn, frozen)
    else:
        from openpyxl.utils import get_column_letter
        headers = {}
        for sheet, row, values in table_rows(path):
            if sheet not in headers and any(values):
                headers[sheet] = values
            for col, text in enumerate(values, 1):
                if text:
                    yield dict(sheet=sheet, row=row, cell=f'{get_column_letter(col)}{row}',
                        header=headers.get(sheet, [])[col-1] if col <= len(headers.get(sheet, [])) else '',
                        quality='original_table'), text


def read_page(conn, run_id, frozen, *, cursor=0, max_chars=MAX_CHARS, budget=None):
    """Explicit cursor over physical cells/PDF units; never starts parsing."""
    _, path = revalidate(conn, frozen, host_user(conn, run_id))
    packet = dict(block_id='supplementation.'+frozen['role'], block_version=1, items=[], originals=[],
        status='partial', coverage=dict(expected_count=0, delivered_count=0, pending_count=0), gaps=[],
        has_more=False, next_cursor=None, source_refs=[],
        delivery=dict(material_id='sup_'+hashlib.sha256(encoded([run_id,frozen['file_id'],cursor]).encode()).hexdigest()[:24],
                      payload_hash='0'*64, chars=0))
    total = 0; stopped = False
    for index, (locator, text) in enumerate(units(conn, frozen, path)):
        if budget:
            budget.remaining()
            if budget.clock()-budget.prefetch_started >= budget.limits['max_prefetch_seconds']:
                packet['gaps'].append(dict(code='supplement_prefetch_time_cap',file_id=frozen['file_id']))
                packet.update(has_more=True,next_cursor=index)
                break
        total += 1
        if index < cursor: continue
        if stopped: continue
        # Whole source units/cells only. A large unit becomes an explicit gap.
        ref = 'sup_'+hashlib.sha256(encoded([run_id,frozen['file_id'],frozen['file_sha256'],locator,index]).encode()).hexdigest()[:32]
        source = dict(source_ref=ref, general_run_id=run_id, file_id=frozen['file_id'],
            file_sha256=frozen['file_sha256'], role=frozen['role'], location=locator, quality=locator.get('quality'), start=0, end=len(text),
            excerpt=text, content_hash=hashlib.sha256(text.encode()).hexdigest(), document_name=frozen['original_name'], page_no=locator.get('page_no'),
            channel='supplement_reference' if frozen['role']=='reference' else 'supplemental_patient_data',
            association_confirmed=frozen.get('association_confirmed', False),
            original_page_url=f'/api/v1/skill-runs/{run_id}/supplement-sources/{ref}')
        item = dict(source_ref=ref, text=text, source=source)
        if frozen['role']=='patient_data':
            item.update(fact_id=ref, dimension='other', record_refs=[dict(source_ref=ref)])
        if size({**packet, 'items':packet['items']+[item]}) > max_chars-350:
            packet['gaps'].append(dict(code='supplement_delivery_budget', file_id=frozen['file_id'], cursor=index))
            packet.update(has_more=True, next_cursor=index); stopped=True; continue
        packet['items'].append(item)
    packet['coverage'] = dict(expected_count=total, delivered_count=len(packet['items']),
                             pending_count=max(0,total-cursor-len(packet['items'])))
    if frozen['location']['kind'] == 'pdf':
        missing = [p['page_no'] for p in frozen['location']['pages'] if p['status'] not in ('success','low_confidence','suspected_blank') or not p['artifact_path']]
        if missing: packet['gaps'].append(dict(code='supplement_pages_not_ready',file_id=frozen['file_id'],pages=missing))
    if not total:
        packet['gaps'].append(dict(code='supplement_parse_not_ready', file_id=frozen['file_id']))
    if frozen['role']=='patient_data':
        packet['gaps'].append(dict(code='supplement_medications_outside_ledger',
            detail='本次附件中的用药不在主清单完整性承诺内；补充事实与病历中心冲突时并列，需人工核对。'))
    packet['status'] = 'partial' if packet['gaps'] else 'complete'
    revalidate(conn, frozen, host_user(conn, run_id))
    return packet


def prepare(conn, run_id, budget=None):
    packets = []
    frozen_files = frozen_inputs(conn, run_id)
    for index, frozen in enumerate(frozen_files):
        remaining = MAX_CHARS-size(packets)-2 - (len(frozen_files)-index-1)*600
        if remaining < 700:
            packets.append(dict(block_id='supplementation.'+frozen['role'],block_version=1,items=[],originals=[],
                status='partial',coverage=dict(expected_count=0,delivered_count=0,pending_count=0),
                gaps=[dict(code='supplement_delivery_budget',file_id=frozen['file_id'])],has_more=True,
                delivery=dict(material_id=frozen['file_id'],payload_hash='0'*64,chars=0),source_refs=[]))
        else:
            if budget:
                from app.services.material_blocks.run_budget import BudgetExceeded
                try: budget.prefetch()
                except BudgetExceeded:
                    remaining = 0
            if remaining:
                packets.append(read_page(conn,run_id,frozen,max_chars=remaining,budget=budget))
            else:
                packets.append(dict(block_id='supplementation.'+frozen['role'],block_version=1,items=[],originals=[],
                    status='partial',coverage=dict(expected_count=0,delivered_count=0,pending_count=0),
                    gaps=[dict(code='supplement_prefetch_budget',file_id=frozen['file_id'])],has_more=True,
                    delivery=dict(material_id=frozen['file_id'],payload_hash='0'*64,chars=0),source_refs=[]))
    # Defensive assertion includes the entire JSON envelope, not just excerpts.
    if size(packets) > MAX_CHARS:
        raise ValueError('SUPPLEMENT_DELIVERY_BUDGET_EXCEEDED')
    return packets


def private_area(delivery, conn, run_id):
    return dict(run_id=run_id, frozen_files=frozen_inputs(conn,run_id),
                receipts=delivery.supplement_receipts, delivery={ref:ranges for ref,ranges in delivery.ranges.items()
                    if ref in delivery.supplement_receipts})


def resolve_ref(conn, run_id, claim, role, delivery):
    if not isinstance(claim, dict) or set(claim)-{'source_ref','subrange'} or not isinstance(claim.get('source_ref'), str):
        return None, 'supplement_ref_invalid'
    source = (delivery.supplement_receipts if delivery else {}).get(claim['source_ref'])
    if not source: return None, 'supplement_ref_not_delivered'
    if source['general_run_id'] != run_id: return None, 'supplement_cross_run'
    if source['role'] != role: return None, 'supplement_role_mismatch'
    frozen = next((f for f in frozen_inputs(conn,run_id) if f['file_id']==source['file_id']), None)
    if not frozen or frozen['role'] != role: return None, 'supplement_not_frozen'
    if source['file_sha256'] != frozen['file_sha256'] or hashlib.sha256(source['excerpt'].encode()).hexdigest() != source['content_hash']:
        return None, 'supplement_receipt_hash_changed'
    revalidate(conn, frozen, host_user(conn,run_id))
    limits = claim.get('subrange', dict(start=source['start'],end=source['end']))
    if (not isinstance(limits,dict) or set(limits)!={'start','end'} or
            any(type(limits[k]) is not int for k in limits) or
            not delivery.allows(source['source_ref'],limits['start'],limits['end'])):
        return None, 'supplement_range_not_delivered'
    return {**source, **limits, 'excerpt':source['excerpt'][limits['start']:limits['end']]}, None


def check_report_access(conn, run_id, user_id):
    """The report body embeds attachment text, so source-link ACL alone is insufficient."""
    row = fetch_one(conn, 'SELECT output_object_json FROM general_runs WHERE run_id=%s', (run_id,))
    report = loads_json((row or {}).get('output_object_json'), {}) or {}
    refs = [ref for fact in report.get('facts',[]) for ref in fact.get('record_refs',[])]
    refs += [ref for issue in report.get('issues',[]) for ref in issue.get('basis_refs',[])]
    files = {ref['file_id'] for ref in refs if ref.get('channel') in ('supplemental_patient_data','supplement_reference')}
    if report:
        # Even failed drafts can carry model-supplied text. Guard the whole saved
        # report against all frozen materials, not just successfully resolved refs.
        files.update(f['file_id'] for f in frozen_inputs(conn, run_id))
    if not files: return None
    user = load_user(conn,user_id)
    try:
        for file_id in files: readable_file(conn,file_id,user,verify_content=False)
    except (HTTPException,ValueError,OSError):
        return 'SUPPLEMENT_REPORT_ACCESS_DENIED: 您无权读取这份报告引用的补充资料，请联系资料上传人。'
    return None


def source_for_viewer(conn, run_id, source_ref, user_id):
    from app.services.object_access_policy import check_object_read_access
    user = load_user(conn,user_id)
    error = check_object_read_access(conn,table_name='general_runs',id_column='run_id',id_value=run_id,
                                     user_id=user_id,role=user.role,owner_column='user_id')
    if error: raise HTTPException(403,'SUPPLEMENT_REPORT_ACCESS_DENIED')
    row = fetch_one(conn,'SELECT trace_json FROM general_runs WHERE run_id=%s',(run_id,))
    area = (loads_json((row or {}).get('trace_json'),{}) or {}).get(PRIVATE_KEY,{})
    source = area.get('receipts',{}).get(source_ref)
    if area.get('run_id') != run_id or not source or source.get('general_run_id') != run_id:
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_FOUND')
    frozen = next((f for f in area.get('frozen_files',[]) if f['file_id']==source['file_id']),None)
    if not frozen: raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_FOUND')
    revalidate(conn,frozen,user)
    if not any(a <= source['start'] < source['end'] <= b for a,b in area.get('delivery',{}).get(source_ref,[])):
        raise HTTPException(404,'SUPPLEMENT_SOURCE_NOT_DELIVERED')
    return source, readable_file(conn,source['file_id'],user)[1]
