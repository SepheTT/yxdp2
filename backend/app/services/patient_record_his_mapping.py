"""MDA template mapping. Every source row survives; no model or database calls."""
from __future__ import annotations
import copy
import re
from app.schemas.patient_record_snapshots import SourceLocator
from app.services.patient_record_fact_schema import SCHEMAS

LEGACY_MAPPING_VERSION = 'mda-medication-treatment/v1'
from app.services.patient_record_his_structured import VERSION as MAPPING_VERSION
MEDICATION_PROJECTION_VERSION = 'mda-medication-treatment/v2'
LABELS = {
    'drug_name': ('药品名称',), 'dose': ('剂量',), 'route': ('给药途径',),
    'frequency': ('给药频次', '频次'), 'order_start_date': ('医嘱开始日期', '医嘱开始时间'),
    'order_end_date': ('医嘱结束日期', '医嘱结束时间'),
    'execution_date': ('执行日期', '执行时间'), 'treatment_name': ('治疗项目名称',),
    'treatment_type': ('治疗类型',),
}
ORDER_SOURCES = ('LONGTERM_ORDER', 'TEMPORARY_ORDER')
# Only explicit operation descriptions qualify; numeric/unknown codes do not.
PROCEDURE_TYPES = frozenset(('操作', '手术', '治疗操作', 'procedure', 'surgery'))


def structured_field_labels(row_type):
    kind = row_type.removeprefix('V_')
    if kind in ('MEDICATION', 'TREATMENT'):
        fields = ('drug_name', 'dose', 'route') if kind == 'MEDICATION' else ('treatment_name', 'treatment_type')
        fields += ('frequency', 'order_start_date', 'order_end_date', 'execution_date')
        return {key: LABELS[key][0] for key in fields}
    if kind == 'LAB_ITEM':
        return dict(item_name='项目名称', item_value='结果值', item_unit='结果单位', reference_range='参考范围',
                    abnormal_flag='异常标记', report_time='报告时间', sampling_time='采样时间', test_time='检测时间')
    if kind == 'CASE_INFO':
        return dict(department='科室', age='年龄', gender='性别', height='身高', weight='体重')
    return {}


def map_fields(detail, keys):
    """Bind the complete labelled template value, never a global substring search."""
    raw = detail.get('data_json') or {}
    text = detail['data_content']; values = {}; sources = {}; issues = []
    if detail.get('decode_status') != 'decoded_object':
        return values, sources, ['FIELD_JSON_INVALID']
    for key in keys:
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            issues.append('FIELD_MISSING:' + key); continue
        values[key] = value
        labels = '|'.join(re.escape(s) for s in LABELS[key])
        matches = list(re.finditer(r'(?m)^\s*-?\s*(?:' + labels + r')\s*[:：][ \t]*(.*?)[ \t]*$', text))
        # A template field occurring twice is ambiguous even if both values agree.
        if len(matches) != 1:
            issues.append('FIELD_SOURCE_UNSUPPORTED:' + key); continue
        m = matches[0]
        if m[1] != value:
            issues.append('FIELD_BODY_CONFLICT:' + key); continue
        sources[key] = dict(json_pointer='/' + key, raw_value=value,
                            detail_start=m.start(1), detail_end=m.end(1), excerpt=value)
    return values, sources, issues


def map_order(detail):
    longterm = detail['data_source'] == 'LONGTERM_ORDER'
    fields = {'drug_name': 'name', 'dose': 'dose', 'route': 'route', 'frequency': 'frequency'}
    if longterm: fields.update(order_start_date='start_time', order_end_date='stop_time')
    else: fields['execution_date'] = 'event_time_raw'
    values, sources, issues = map_fields(detail, fields)
    if detail['data_source'] not in ORDER_SOURCES: issues.append('TEMPLATE_UNSUPPORTED')
    return dict(detail_id=detail['id'], dimension='medication_order', source_role='order',
        fields={fields[k]:v for k,v in values.items()},
        field_sources={fields[k]:s for k,s in sources.items()}, issues=issues,
        metadata={k:v for k,v in (detail.get('data_json') or {}).items() if k not in fields},
        order_type='长期' if longterm else '临时')


def map_treatment(detail):
    keys = ['treatment_name', 'treatment_type', 'frequency']
    keys += ['order_start_date', 'order_end_date'] if detail['data_source']=='LONGTERM_ORDER' else ['execution_date']
    values, sources, issues = map_fields(detail, keys)
    if detail['data_source'] not in ORDER_SOURCES: issues.append('TEMPLATE_UNSUPPORTED')
    operation = values.get('treatment_type') in PROCEDURE_TYPES and 'treatment_type' in sources
    return dict(detail_id=detail['id'], dimension='procedure' if operation else None,
        source_role='treatment_order', fields={'name':values.get('treatment_name')},
        field_sources={'name':sources['treatment_name']} if 'treatment_name' in sources else {},
        issues=issues, metadata=values, metadata_sources=sources, assertion='计划', operation=operation)


def attach_daily_rows(details):
    """A complete signature is association evidence only, never a deduplication key."""
    output = []
    from collections import defaultdict
    by_id={d['id']:d for d in details}; signatures=defaultdict(list); field_checks={}
    def checked(d, keys):
        key=d['id']
        if key not in field_checks:field_checks[key]=map_fields(d,keys)[2]
        return field_checks[key]
    for base in details:
        if base['data_type'] not in ('MEDICATION','TREATMENT') or base['data_source']!='LONGTERM_ORDER' or base.get('decode_status')!='decoded_object':continue
        keys=(['drug_name','dose','route','frequency'] if base['data_type']=='MEDICATION' else ['treatment_name','treatment_type','frequency'])+['order_start_date','order_end_date']
        raw=base.get('data_json') or {}
        if all(isinstance(raw.get(k),str) for k in keys):signatures[(base['data_type'],tuple(raw.get(k) for k in keys))].append(base)
    for daily in details:
        if daily['data_type'] not in ('V_MEDICATION', 'V_TREATMENT'): continue
        kind = daily['data_type'][2:]
        keys = (['drug_name', 'dose', 'route', 'frequency'] if kind=='MEDICATION'
                else ['treatment_name', 'treatment_type', 'frequency']) + ['order_start_date', 'order_end_date']
        raw = daily.get('data_json') or {}; matches = []
        reason = None
        if daily['data_source']!='LONGTERM_ORDER' or daily.get('decode_status')!='decoded_object':
            reason = 'DAILY_TEMPLATE_UNSUPPORTED'
        elif raw.get('order_id'):
            base=by_id.get(str(raw['order_id']))
            matches=[base] if base and base['data_type']==kind and base['data_source']==daily['data_source'] else []
        elif any(not isinstance(raw.get(k),str) or not raw[k].strip() for k in keys):
            reason = 'DAILY_SIGNATURE_INCOMPLETE'
        else:
            matches = signatures.get((kind,tuple(raw[k] for k in keys)),[])
        field_issues = checked(daily,keys)
        if field_issues: reason = 'DAILY_FIELDS_NEED_REVIEW'
        if any(checked(base,keys) for base in matches): reason='DAILY_BASE_FIELDS_NEED_REVIEW'
        status = 'unsupported' if reason else 'attached' if len(matches)==1 else 'ambiguous' if matches else 'orphan'
        output.append(dict(detail_id=daily['id'], role='daily_expansion', status=status,
            order_detail_ids=[d['id'] for d in matches], reason_code=reason,
            date_raw=raw.get('date'), day_number=raw.get('day_number'),
            actual_administration_established=False))
    return output


def field_navigation(snapshot, detail_id, field):
    """Return all exact intersecting units; never turn navigation into a receipt."""
    refs = []
    detail=next((d for d in snapshot.get('details',[]) if d['id']==detail_id),None)
    for u in snapshot['units']:
        loc = u['source']['locator']
        if loc['detail_id'] != detail_id: continue
        a = max(field['detail_start'], loc['detail_start']); b = min(field['detail_end'], loc['detail_end'])
        if a >= b: continue
        refs.append({**{k:snapshot[k] for k in ('version_id','parse_run_id','generation_id') if k in snapshot},
            'unit_id':u['unit_id'], 'page_no':None, 'row_no':None,
            'locator':{**loc, 'start':a-loc['detail_start'], 'end':b-loc['detail_start'],
                       'detail_start':a, 'detail_end':b},
            'json_pointer':field.get('json_pointer'), 'raw_value':field.get('raw_value'),
            'detail_no':detail['source_order']+1 if detail else None,'date_raw':detail.get('visit_date') if detail else None,
            'document_type':next((d['document_type'] for d in snapshot.get('documents',[]) if u['unit_id'] in d['unit_ids']),None),
            'excerpt':u['full_text'][a-loc['detail_start']:b-loc['detail_start']],
            'citation_eligible':False})
    return refs


def validate_atom_locator(atom):
    loc = SourceLocator.model_validate(atom.get('locator')).model_dump()
    if (atom['page_no'] is not None or loc['unit_id']!=atom['unit_id'] or
            loc['record_document_id']!=atom['document_id'] or
            loc['end']-loc['start']!=len(atom['text']) or
            loc['detail_end']-loc['detail_start']!=len(atom['text'])):
        raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    return loc


def build_work(snapshot):
    from app.services import patient_record_facts as facts
    owners = {uid:d for d in snapshot['documents'] for uid in d['unit_ids']}
    jobs = []
    from collections import defaultdict
    by_detail = defaultdict(list)
    for unit in snapshot['units']: by_detail[unit['source']['locator']['detail_id']].append(unit)
    current = snapshot.get('mapping_version') == MAPPING_VERSION
    for detail in snapshot['details']:
        units = by_detail[detail['id']]
        atoms = []
        for u in units:
            doc = owners[u['unit_id']]; a = facts._atom(u, doc, u['full_text'], end=len(u['full_text']))
            a['locator'] = {**u['source']['locator'], 'record_document_id':doc['document_id']}
            if any(a['locator'][k]!=snapshot[k] for k in ('version_id','parse_run_id')) or a['locator']['manifest_sha256']!=snapshot['manifest_ref']:
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            if snapshot.get('file_sha256') and a['locator']['snapshot_sha256']!=snapshot['file_sha256']:
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            a['detail_id'] = detail['id']; validate_atom_locator(a); atoms.append(a)
            a.update(detail_no=detail['source_order']+1,date_raw=detail.get('visit_date'))
        if not atoms: # Empty rows still belong to the detail coverage denominator.
            continue
        structured = detail['data_type'] in ('MEDICATION','TREATMENT','V_MEDICATION','V_TREATMENT')
        kind = 'his_mapping' if current or structured else 'text' if snapshot['processing_mode']=='full' else 'his_deferred'
        # Narrative extraction stays bounded and never sees another detail.
        groups = [atoms] if current or structured else [[a] for a in atoms]
        for group in groups:
            job = dict(kind=kind, atoms=group, detail=detail, source_kind='mda_medcase')
            if current: job['structured_version'] = MAPPING_VERSION
            jobs.append(job)
    for n, job in enumerate(jobs):job.update(work_index=n, input_hash=facts.digest(job))
    return jobs


def legacy_advance(work):
    from app.services import patient_record_facts as facts
    detail = work['detail']; typ = detail['data_type']; mapped = None
    if typ=='MEDICATION': mapped = map_order(detail)
    elif typ=='TREATMENT': mapped = map_treatment(detail)
    issues = mapped['issues'] if mapped else []
    result = []; atoms = work['atoms']
    if mapped and mapped['dimension'] and mapped['field_sources'].get('name'):
        raw_fields = {k:v for k,v in mapped['fields'].items() if k in mapped['field_sources'] and k!='event_time_raw'}
        raw_fields['assertion'] = '计划' if typ=='TREATMENT' else '医嘱'
        if typ=='MEDICATION': raw_fields['order_type'] = mapped['order_type']
        fields = SCHEMAS[mapped['dimension']].model_validate(raw_fields).model_dump(exclude_none=True)
        sources = []
        for a in atoms:
            spans = {}; bindings = {}
            for key, field in mapped['field_sources'].items():
                for ref in field_navigation({'units':[{'unit_id':a['unit_id'],'full_text':a['text'],'source':{'locator':a['locator']}}]}, detail['id'], field):
                    spans[key] = ref['excerpt']; bindings[key] = ref
            sources.append({**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no','document_id','document_type','table_id','start','end')},
                'locator':a['locator'], 'excerpt':a['text'], 'field_spans':spans, 'field_sources':bindings,
                'content_hash':facts.digest(a['text']), 'can_highlight':True, 'coordinates':{},
                'source_role':mapped['source_role'], 'metadata':mapped['metadata'],
                'detail_no':detail['source_order']+1,'date_raw':detail.get('visit_date'),
                'metadata_field_sources':mapped.get('metadata_sources',{}), 'citation_eligible':False})
        result.append(dict(fact_id=facts.digest([detail['id'],fields]), dimension=mapped['dimension'], fields=fields,
            field_columns={}, normalized={}, time_precision={}, quality='needs_review' if issues else 'confirmed',
            combination_unclear=False, combination_group=None, atom_id=atoms[0]['atom_id'],
            source=sources[0], sources=sources, report_group=atoms[0]['atom_id'], his_mapping=LEGACY_MAPPING_VERSION))
    code = 'NARRATIVE_DEFERRED' if work['kind']=='his_deferred' else 'HIS_FIELDS_NEED_REVIEW' if issues else None
    return dict(status='complete', facts=result, audits=[], mapping=mapped,
        outcomes=[{**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},
            'status':'needs_review' if code else 'extracted' if result else 'no_fact', 'reason_code':code} for a in atoms])


def advance(work):
    if work.get('structured_version') != MAPPING_VERSION:
        return legacy_advance(work)
    from app.services.patient_record_his_structured import map_detail, emit
    detail=work['detail']; typ=detail['data_type']
    if typ in ('MEDICATION','TREATMENT','V_MEDICATION','V_TREATMENT'):
        result=legacy_advance(work)
        for fact in result['facts']:
            fact['his_mapping']=MAPPING_VERSION
            missing={k:'missing' for k in ('dose','route','frequency','unit') if not fact['fields'].get(k)} if typ=='MEDICATION' else {}
            if typ=='MEDICATION':
                raw=detail.get('data_json') or {}; date=raw.get('execution_date')
                if detail['data_source']=='TEMPORARY_ORDER' and date and result['mapping']['field_sources'].get('event_time_raw'):
                    fact['fields']['start_time']=date
                    for source in fact['sources']:
                        if 'event_time_raw' in source['field_spans']:
                            source['field_spans']['start_time']=source['field_spans']['event_time_raw']
                            source['field_sources']['start_time']=source['field_sources']['event_time_raw']
                missing.update({k:'missing' for k in ('start_time','stop_time') if not fact['fields'].get(k)})
                fact['time_precision']={k:'day' if re.fullmatch(r'\d{4}-\d{2}-\d{2}',v) else 'raw' for k,v in fact['fields'].items() if k in ('start_time','stop_time')}
                for key in ('start_time','stop_time'):
                    if fact['time_precision'].get(key)=='day':missing[key+'_clock']='missing'
                dose=result['mapping']['field_sources'].get('dose')
                if dose:
                    unit=re.search(r'(?i)(万单位|万[Uu]|IU|μg|ug|mg|kg|ml|g|U|单位|毫克|微克|克|毫升|升|片|粒|袋|支|滴|贴|喷|瓶|包|丸|枚)(?:$|/)',dose['raw_value'])
                    if unit:
                        fact['fields']['unit']=unit[1];missing.pop('unit',None)
                        binding={**dose,'detail_start':dose['detail_start']+unit.start(1),'detail_end':dose['detail_start']+unit.end(1),'excerpt':unit[1],'raw_value':unit[1]}
                        for source in fact['sources']:
                            loc=source['locator'];a=max(binding['detail_start'],loc['detail_start']);b=min(binding['detail_end'],loc['detail_end'])
                            if a<b:source['field_spans']['unit']=detail['data_content'][a:b];source['field_sources']['unit']=binding
            # A populated JSON field with no literal template binding is not
            # source absence. Preserve its raw value and reason for manual review.
            unbound={}
            for key in list(missing):
                value=result['mapping']['fields'].get(key)
                if value:
                    missing[key]='source_conflict' if 'FIELD_BODY_CONFLICT:'+key in result['mapping']['issues'] else 'source_unbound'
                    unbound[key]=value
            if unbound:fact['his_metadata']={'unbound_fields':unbound,'binding_issues':result['mapping']['issues']}
            fact['missing_fields']=missing
            if missing:fact['quality']='needs_review'
        return result
    mapped=map_detail(detail);items=[emit(work,item) for item in mapped]
    items=[item for item in items if item]
    return dict(status='complete',facts=items,audits=[],mapping=None,outcomes=[{
        **{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},
        'status':'extracted' if items else 'needs_review','reason_code':None if items else 'HIS_UNSTRUCTURED_SOURCE'} for a in work['atoms']])


def revalidate_result(work, result):
    from app.services import patient_record_facts as facts
    expected = advance(work)
    if result['facts']!=expected['facts'] or result['outcomes']!=expected['outcomes']:
        raise ValueError('COVERAGE_INVALID')
    return [(f"{work['work_index']}:{n}",copy.deepcopy(f)) for n,f in enumerate(expected['facts'])]


def project_medications(snapshot, catalog):
    from app.services.patient_record_medication_projection import identity, compact, SEMANTIC_FIELDS
    output = {k:snapshot[k] for k in ('encounter_id','version_id','parse_run_id','structure_id','generation_id','file_sha256')}
    output.update(source_kind='mda_medcase',manifest_ref=snapshot['manifest_ref'],
        expected_detail_count=snapshot['expected_detail_count'],projection_version=MEDICATION_PROJECTION_VERSION,
        catalog_ref=catalog['ref'],items=[],unresolved_items=[],excluded_items=[],row_decisions=[],span_decisions=[],
        unit_decisions=[],detail_decisions=[],partitions={k:[] for k in
            ('order','discharge_medication','administration_record','narrative_mention','billing','prior','planned','negated','consented')},
        limitations=[dict(code='source_rows_only',detail='仅核对本次快照源行；医院资料完整性未建立，出院带药资料未提供。')])
    daily = {d['detail_id']:d for d in attach_daily_rows(snapshot['details'])}
    objects = {}
    for detail in snapshot['details']:
        typ = detail['data_type']; did = detail['id']
        decision = dict(detail_id=did,data_type=typ,data_source=detail['data_source'],item_ids=[])
        if did in daily:
            decision.update(daily[did]); output['detail_decisions'].append(decision); continue
        if typ not in ('MEDICATION','TREATMENT'):
            decision.update(role='narrative',status='processed' if snapshot.get('processing_mode')=='full' else 'deferred',
                reason_code=None if snapshot.get('processing_mode')=='full' else 'NARRATIVE_DEFERRED')
            if not detail['data_content']: decision.update(status='empty',reason_code='SOURCE_EMPTY')
            output['detail_decisions'].append(decision); continue
        mapped = map_order(detail) if typ=='MEDICATION' else map_treatment(detail)
        fields = mapped['fields']; issues = list(mapped['issues']); name = fields.get('name')
        canonical = catalog['entries'].get(compact(name)) if name else None
        non_drug = typ=='TREATMENT' and mapped['metadata'].get('treatment_type') in PROCEDURE_TYPES | {'护理','检查','饮食','物理治疗'}
        if typ=='MEDICATION' and name and not canonical:issues.append('catalog_gap')
        classification = 'non_drug' if non_drug else 'drug' if typ=='MEDICATION' and canonical and not issues else 'undetermined'
        bucket = 'excluded_items' if classification=='non_drug' else 'items' if classification=='drug' else 'unresolved_items'
        reason = 'catalog_gap' if 'catalog_gap' in issues else 'treatment_non_drug' if non_drug else 'his_fields_need_review' if issues else 'treatment_type_unknown' if typ=='TREATMENT' else 'catalog_exact'
        sources = field_navigation(snapshot,did,dict(detail_start=0,detail_end=len(detail['data_content'])))
        # Empty source objects are retained with explicit raw-only navigation.
        if not sources:
            sources=[dict(version_id=snapshot['version_id'],parse_run_id=snapshot['parse_run_id'],generation_id=snapshot['generation_id'],
                unit_id=None,page_no=None,detail_id=did,raw_only=True,citation_eligible=False)]
        item = {**{k:None for k in SEMANTIC_FIELDS},**fields,'item_id':identity([snapshot['version_id'],snapshot['generation_id'],did]),
            'detail_id':did,'name_raw':name,'source_role':mapped['source_role'],
            'order_type':mapped.get('order_type'),'canonical_name':canonical,'classification':classification,
            'classification_reason':reason,'quality':'needs_review' if issues or classification=='undetermined' else 'parsed',
            'issues':issues,'fact_quality':[],'sources':sources,
            'field_sources':{k:field_navigation(snapshot,did,s) for k,s in {**mapped.get('metadata_sources',{}),**mapped['field_sources']}.items()},
            'source_metadata':mapped['metadata'],'daily_expansions':[], 'group_id':None,
            'administration_time':None,'recorded_execution_time':None}
        for key in ('dose','route','frequency','start_time','stop_time'): item[key+'_raw']=fields.get(key)
        for key in ('start_time','stop_time'):
            value=fields.get(key); item[key+'_precision']='day' if value and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value) else 'raw' if value else None
        objects[did]=item; output[bucket].append(item)
        if typ=='MEDICATION':output['partitions']['order'].append(item['item_id'])
        else:output['partitions']['planned'].append(item['item_id'])
        decision.update(role=mapped['source_role'],status='included' if bucket=='items' else 'excluded' if bucket=='excluded_items' else 'unresolved',
            reason_code=reason,item_ids=[item['item_id']])
        output['detail_decisions'].append(decision)
    for decision in daily.values():
        if decision['status']=='attached':
            base=objects[decision['order_detail_ids'][0]]
            detail=next(d for d in snapshot['details'] if d['id']==decision['detail_id'])
            base['daily_expansions'].append({**decision,'sources':field_navigation(snapshot,detail['id'],
                dict(detail_start=0,detail_end=len(detail['data_content'])))})
    # Only already validated narrative facts are projected; their role stays narrative.
    for fact in snapshot.get('facts',[]):
        payload=fact.get('payload',fact); sources=fact.get('sources',payload.get('sources',[]))
        if payload.get('his_mapping') or not sources or sources[0].get('source_role')!='narrative_mention':continue
        fields=payload['fields']; name=fields.get('name'); canonical=catalog['entries'].get(compact(name or ''))
        field_sources={k:[copy.deepcopy(s) for s in sources if k in s.get('field_spans',{})] for k in fields}
        # Like PDF projection's contextual semantic fields, order_type is a
        # classification of validated source context, not a verbatim value.
        # validate_fact deliberately removes it from field_spans. Only this
        # classification may use context; clinical fields still need literal spans.
        if fields.get('order_type') is not None:
            field_sources['order_type']=[{**copy.deepcopy(s), 'rule':'fact_context_classification'} for s in sources]
        item={**{k:None for k in SEMANTIC_FIELDS},**fields,'item_id':identity([snapshot['generation_id'],fact.get('occurrence_id'),payload['fact_id']]),
            'name_raw':name,'source_role':'narrative_mention','classification':'drug' if canonical else 'undetermined',
            'classification_reason':'catalog_exact' if canonical else 'catalog_gap','quality':'needs_review',
            'issues':[],'fact_quality':[payload['quality']],'sources':copy.deepcopy(sources),
            'field_sources':field_sources,
            'group_id':None,'daily_expansions':[]}
        output['items' if canonical else 'unresolved_items'].append(item)
        output['partitions']['narrative_mention'].append(item['item_id'])
    for u in snapshot['units']:
        output['unit_decisions'].append(dict(unit_id=u['unit_id'],read=True,status='read'))
        d=next(d for d in snapshot['details'] if d['id']==u['source']['locator']['detail_id'])
        if d['data_type'] not in ('MEDICATION','TREATMENT','V_MEDICATION','V_TREATMENT'):
            output['span_decisions'].append(dict(unit_id=u['unit_id'],char_start=0,char_end=len(u['full_text']),
                status='processed' if snapshot.get('processing_mode')=='full' else 'deferred',item_ids=[]))
    output['terminology_ref']=(snapshot.get('terminology_context') or {}).get('ref')
    return output


def medication_coverage(snapshot, projection):
    all_items=[i for bucket in ('items','unresolved_items','excluded_items') for i in projection[bucket]]
    roles=('order','treatment_order','administration_record','narrative_mention','discharge_medication','billing')
    decisions=projection['detail_decisions']; expected=[d['id'] for d in snapshot['details']]
    if len(expected)!=snapshot['expected_detail_count'] or len(set(expected))!=len(expected):raise ValueError('COVERAGE_INVALID')
    missing=set(expected)-{d['detail_id'] for d in decisions}
    return dict(status='partial',enumeration_status='complete' if not missing else 'partial',
        source_kind='mda_medcase',expected_page_count=None,expected_detail_count=len(expected),
        expected_detail_ids=expected,manifest_ref=snapshot['manifest_ref'],pages=[],documents=snapshot['documents'],order_tables=[],
        sources={role:dict(status='partial',catalog_gap=0,returned_items=sum(i['source_role']==role for i in all_items),
            completeness='source_rows_only',expected_pages=[],read_pages=[]) for role in roles},
        silent_dropping=len(missing),missing_details=list(missing),missing_rows=[],missing_spans=[],expected_row_keys=[],
        input_spans=[dict(unit_id=u['unit_id'],page_no=None,expected_ranges=[[0,len(u['full_text'])]]) for u in snapshot['units']
            if next(d for d in snapshot['details'] if d['id']==u['source']['locator']['detail_id'])['data_type'] not in ('MEDICATION','TREATMENT','V_MEDICATION','V_TREATMENT')],
        unit_decisions=projection['unit_decisions'],detail_decisions=decisions,
        base_medication_count=sum(d['data_type']=='MEDICATION' for d in snapshot['details']),
        daily_medication_count=sum(d['data_type']=='V_MEDICATION' for d in snapshot['details']),
        hospital_completeness='not_established',fact_extraction_coverage=snapshot.get('fact_coverage',{}),
        fact_extraction_failures=snapshot.get('fact_failures',[]),scan_risk_semantics='not_applicable')
