"""Synthetic source windows for the object-neutral classification contract.

The three schemas share synthetic source-row fixtures only. They are not clinical
answers or production charge/laboratory lookup adapters.
"""
from copy import deepcopy
import json

from tests.support.packet_v2 import LOC, frozen, row
from app.services.check_items_contract import digest
from app.services.packet_v2_contract import digest_text


DOMAINS = {
    'medication':('TEMPORARY_ORDER', 'LONGTERM_ORDER', 'drug_name', 'route', 'execution_date', 'order_start_date'),
    'charge':('CHARGE_LINE', 'SERVICE_LINE', 'item_name', 'request_id', 'charge_date', 'service_date'),
    'laboratory':('RESULT_LINE', 'REQUEST_LINE', 'test_name', 'specimen_id', 'result_date', 'request_date'),
}


def source_rows(domain='medication'):
    member_type, anchor_type, name, key, member_day, anchor_day = DOMAINS[domain]
    rows = []
    for n,typ,day in [(1,member_type,'2026-01-01'),(2,anchor_type,'2026-01-01'),
                      (3,member_type,'2026-02-01'),(4,anchor_type,'2026-02-01')]:
        r = row(n)
        r['data_type'] = typ
        r['raw_fields'] = dict(name='合成对象', **{name:'同名项目',key:'同一精确值',
            member_day if typ == member_type else anchor_day:day})
        r['sources'][0].update(char_end=len(json.dumps(r['raw_fields'],ensure_ascii=False)),
            locator=dict(version_id='synthetic-record', parse_run_id='synthetic-parse'))
        rows.append(r)
    return rows



DOMAIN_FACETS = {
    'medication': dict(name='合成同名对象', code='SYN-M1', route='口服',
        dosage_form='合成片', strength='合成规格', manufacturer='合成制造者'),
    'charge': dict(name='合成同名对象', code='SYN-C1', unit='次',
        service_location='合成位置', billing_method='合成方法'),
    'laboratory': dict(name='合成同名对象', code='SYN-L1', specimen='合成标本',
        method='合成方法甲', unit='合成单位'),
}


def declarations(*names):
    return [dict(id=f'class-{i}', class_name=name,
        definition=name,
        source_set_refs=['peers'], identity_fields=['name'], check_ids=['c1'],
        confirmed=True, source_locator=deepcopy(LOC), guideline_locators=[],
        source_lookup=dict(tool_name='read_drug_label', field_bindings={'drug_name':'name'},
            sections=['合成原文'], context_fields=['date','route']))
        for i,name in enumerate(names or ('甲类',),1)]


def source_window(source_id, text, *, complete=True, material_kind='reference', row_id=None):
    source = dict(source_ref=f'synthetic-ref-{source_id}', source_kind='knowledge',
        source_role='reference', document_id=f'synthetic-document-{source_id}',
        document_version_id='synthetic-document-version', chunk_id=f'synthetic-chunk-{source_id}',
        start=0, end=len(text), text_hash=digest_text(text))
    if material_kind == 'source_row':
        source.update(source_kind='record', source_role='object', general_run_id='synthetic-run',
            encounter_id='synthetic-encounter', version_id='synthetic-record',
            parse_run_id='synthetic-parse', unit_id=f'synthetic-unit-{row_id}', page_no=1)
    return dict(source_id=source_id, text=text, source=source, complete=complete,
        material_kind=material_kind)


def identity(number=1, *, domain='medication', text='合成属性描述：编码为测试值，未直接给出类别。',
        facets=None, complete=True, material_kind='reference', gap_codes=None, row_count=1):
    fields = deepcopy(DOMAIN_FACETS[domain])
    fields.update(facets or {})
    stable_id = 'identity-' + digest(dict(domain=domain, facets=fields))[:20]
    seed = source_rows(domain)[0]
    name_field, date_field = DOMAINS[domain][2], DOMAINS[domain][4]
    rows = []
    for offset in range(row_count):
        raw = deepcopy(seed['raw_fields'])
        raw.update(fields)
        raw[name_field] = fields['name']
        raw[date_field] = f'2026-01-{number + offset:02d}'
        raw['original_end'] = None if offset else '原文未写停用时刻'
        rows.append(dict(row_id=f'{domain}-row-{number}-{offset}', raw_fields=raw,
            context_fields=[date_field,'original_end', 'route' if domain == 'medication' else 'method',
                'explicitly_missing']))
    sid = f'{domain}-window-{number}'
    sources = [] if text is None else [source_window(sid,text,complete=complete,
        material_kind=material_kind,row_id=rows[0]['row_id'])]
    return dict(identity_id=stable_id, identity=fields, rows=rows, sources=sources,
        gap_codes=list(gap_codes or []))


def fixture(*, domain='medication', count=1, names=('甲类',), run_id='synthetic-run', text=None):
    identities = [identity(i+1,domain=domain, facets={'code':f'SYN-{domain}-{i}'},
        **({'text':text} if text is not None else {})) for i in range(count)]
    return frozen(modern=True, projected=True,host_segment=True,reason_first=True), identities, declarations(*names), run_id


def response(items, *, finish_reason='stop', tool_calls=None):
    return dict(content=json.dumps(dict(items=items),ensure_ascii=False),
        finish_reason=finish_reason, tool_calls=[] if tool_calls is None else tool_calls)


def answer(identity_value, class_id='class-1', *, state='member', source=None, quote=None):
    result = dict(identity_id=identity_value['identity_id'], class_id=class_id, state=state,
        reason='依合成来源进行本格判断。', basis=[])
    if state != 'unknown':
        window = source or identity_value['sources'][0]
        result['basis'] = [dict(source_id=window['source_id'],
            quote=window['text'] if quote is None else quote)]
    return result


def cell_map(value):
    return {(c['identity_id'],c['class_id']):c for c in value['cells']}


def expected_pairs(plan):
    return [tuple(pair) for segment in plan['segments'] for pair in segment['expected_cells']]


def solve(adapter, plan, *, state='member'):
    by_id = {i['identity_id']:i for i in plan['identities']}
    outputs = []
    for segment in plan['segments']:
        items = [answer(by_id[iid],cid,state=state) for iid,cid in segment['expected_cells']]
        outputs.append(adapter.process(segment,response(items)))
    return adapter.finalize(plan,outputs)


def page_mapping(identities, *, targets=(), include_sources=True, start_ref=1):
    result = {}
    for item in identities:
        for row in item['rows']:
            ref = f'E{start_ref:04d}';start_ref += 1
            text = json.dumps(row['raw_fields'],ensure_ascii=False)
            source = dict(source_ref=f"raw-{row['row_id']}", source_kind='record',source_role='object',
                general_run_id='synthetic-run', encounter_id='synthetic-encounter',version_id='synthetic-record',
                parse_run_id='synthetic-parse',unit_id=f"unit-{row['row_id']}",page_no=1,start=0,end=len(text))
            result[ref] = dict(kind='source_row',wire_kind='target_row' if row['row_id'] in targets else 'background_row',
                object_ids=[row['row_id']],text=text,source=source,check_ids=[])
    if include_sources:
        seen = set()
        for item in identities:
            for window in item['sources']:
                if window['source_id'] in seen:
                    continue
                seen.add(window['source_id'])
                ref = f'E{start_ref:04d}';start_ref += 1
                result[ref] = dict(kind=window['material_kind'],
                    wire_kind='reference' if window['material_kind']=='reference' else 'background_row',
                    classification_source_id=window['source_id'], text=window['text'],
                    source=deepcopy(window['source']),object_ids=[],check_ids=[])
    return result
