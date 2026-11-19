"""Entirely synthetic v2 declarations, source fields and exact originals."""
from copy import deepcopy
from types import SimpleNamespace

from app.services.check_items_contract import ROLES, freeze
from app.services.per_check_packet_contract import digest, freeze_packet_version
from app.services.packet_v2_contract import digest_text
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB

TEXT = '合成原始要求：枚举字段、关联背景、准备计算、按每项范围判断。'
LOC = dict(path='logic_notes', start=0, end=len(TEXT), text_hash=digest_text(TEXT))
ROUTE = dict(model_id='synthetic-model', model_name='qwen3.6-35b-a3b', provider_id='synthetic-provider',
    api_base_fingerprint='synthetic-endpoint-hash', config_version=1)


CAPACITY = dict(accepted_input_tokens=200000, effective_input_tokens=180000, output_tokens=32768, source='synthetic-approved',
    packet_v2=dict(context_window_tokens=262144, engineering_input_cap=180000,
        max_tokens_semantics='total_output', chat_template_identity='synthetic-template/v1',
        temperature_range=[0,1], top_p_range=[.1,1], thinking_modes=['enabled','disabled'],
        thinking_transport='chat_template_kwargs'))


def version(check_count=3):
    checks = [dict(check_id=f'c{i+1}', label=f'检查{i+1}', instruction='合成检查要求', source_quote=TEXT,
        assessed_basis_roles=list(ROLES), scope_basis_roles=['object_original'], input_scope=dict(complete_object=True),
        references=[]) for i in range(check_count)]
    value_sets = {
        'names':dict(values=['甲', '乙', '丙'], aliases={'甲别名':'甲'}, confirmed=True, source_locator=LOC),
        'kinds':dict(values=['x', 'y'], confirmed=True, source_locator=LOC),
        'repeats':dict(values=['x'], confirmed=True, source_locator=LOC)}
    prep = dict(schema_version='fact_preparation/v1', value_sets=value_sets, parameters={},
        source_sets=[dict(id='peers', record_source='source_rows', data_types=['SYNTHETIC'],
            name_field='name', exact_names_ref='names', field_value_sets={'kind':'kinds'}, unresolved_policy='retain_as_unknown',
            member_identity_fields=['detail_id'], association_fields=['name'], source_locator=LOC)], columns=[], calculations=[],
        scope_annotation=dict(operation='verified_event_shape/v1', source_set_ref='peers', date_field='date', date_role='source_date',
            required_fields=['name','kind','date'], repeat_member_field='kind', repeat_member_set_ref='repeats', confirmed=True,
            display_labels={'verified_single_member':'单行形态','verified_multiple_dates':'多日期形态',
                'verified_same_date_repeat_members':'同日重复成员','undetermined':'未定'},
            excluded_check_ids_by_shape={'verified_single_member':[c['check_id'] for c in checks[1:]]}, source_locator=LOC))
    rule = dict(rule_id='rule_one', label='合成规则', text=TEXT, check_ids=[c['check_id'] for c in checks], source_locator=LOC)
    return dict(skill_id='synthetic-skill', skill_version_id='synthetic-version', runtime_mode='deep_agent',
        execution_protocol='tool_runtime_v1', evidence_required=True, authoring_meta=dict(evidence_required=True), logic_notes=TEXT,
        input_schema=dict(fields=[dict(key='record', label='病历', type='encounter', required=True)]),
        output_schema=dict(result_contract=dict(schema_version='check_items/v1', kind='patient_record_report',
            object_collection='record_source_rows', source_rows=dict(selections=[dict(data_types=['SYNTHETIC'], name_field='name', source_locator=LOC)]), checks=checks)),
        skill_config=dict(record_reading_contract='bound_document_items_per_object_v1',
            packet_execution=dict(mode='per_check_packet/v2', packet_spec_version=2, group_by='record',
                page_unit='object_with_all_checks', evidence_policy='layered_evidence/v1'),
            packet_runtime=dict(model=ROUTE['model_name'], temperature=.3, top_p=.95, thinking='enabled', max_tokens=16384,
                concurrency=2, total_token_limit=1000000), shared_instructions='按合成声明逐项判断', local_rules=[rule],
            material_plan=dict(schema_version='material_plan_v1', blocks=[dict(key='original',block='record.original_pages',version=1,params={})],
                ledger_mode='not_applicable', fact_preparation=prep),
            answer_contract=dict(label_aliases={'正常':'no_concern','有问题':'issue','问题':'issue','待人工':'manual_required','不适用':'not_applicable'},
                allowed_combinations={c['check_id']:{'applicable':['issue','no_concern','manual_required'], 'excluded':['not_applicable']}
                    for c in checks}),
            judgement_policy=dict(schema_version='judgement_policy/v1', policy_id='synthetic-policy',policy_version='1',
                authoring_checkpoint_ref={'id':'synthetic-checkpoint','hash':digest(TEXT)}, platform_policy_ref='layered_evidence/v1',
                checks={c['check_id']:dict(local_policy_state='partly_unspecified',general_policy_topic_refs=['synthetic-detail'],
                    rule_refs=['rule_one'],reference_refs=[]) for c in checks})))


def row(n, name='甲', day='2026-01-01', kind='x', *, verified=True):
    return dict(row_id=f'o{n}', detail_id=f'd{n}', data_type='SYNTHETIC',
        raw_fields=dict(name=name, date=day, kind=kind, amount=n), verified=verified,
        sources=[dict(unit_id=f'u{n}', page_no=1, char_start=0, char_end=4)])


def frozen(version_value=None, *, modern=False, projected=False, host_segment=False, reason_first=False,
           compact_coverage=False, archived_analysis=False):
    from app.services.packet_v2_capacity import freeze_capacity
    v = version_value or version()
    capacity=deepcopy(CAPACITY)
    tokenizer=v['skill_config']['packet_runtime'].get('tokenizer')
    if tokenizer:capacity['packet_v2']['tokenizer_sha256']=tokenizer['sha256']
    route = dict(**ROUTE,capacity_contract=freeze_capacity(SimpleNamespace(model_capacity=capacity),v['skill_config']['packet_runtime']))
    result = freeze_packet_version(v, run_id='synthetic-run', content_hash='synthetic-content', route_identity=route,
        compact_coverage=compact_coverage)
    if not archived_analysis:
        result.pop('answer_reason_policy')
        result['packet_spec_hash'] = digest({k:v for k,v in result.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        result['snapshot_hash'] = digest({k:v for k,v in result.items() if k != 'snapshot_hash'})
    if not reason_first:
        # Historical requests must keep their exact label-first system bytes.
        result.pop('reason_before_label')
        result['packet_spec_hash'] = digest({k:v for k,v in result.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        result['snapshot_hash'] = digest({k:v for k,v in result.items() if k != 'snapshot_hash'})
    if not host_segment:
        result.pop('narrative_request_contract')
        result['packet_spec_hash'] = digest({k:v for k,v in result.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        result['snapshot_hash'] = digest({k:v for k,v in result.items() if k != 'snapshot_hash'})
    if not projected:
        # Historical wire/qualification fixtures opt in to new contracts explicitly.
        result.pop('input_projection')
        result.pop('citation_role_policy')
        result['packet_spec_hash'] = digest({k:v for k,v in result.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        result['snapshot_hash'] = digest({k:v for k,v in result.items() if k != 'snapshot_hash'})
    if not modern:
        # Explicit historical snapshot for the existing legacy-wire regressions.
        result.pop('output_contract')
        result.pop('background_encoding')
        result['packet_spec_hash'] = digest({k:v for k,v in result.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        result['snapshot_hash'] = digest({k:v for k,v in result.items() if k != 'snapshot_hash'})
    return result


def snapshot(rows, version_value=None):
    v = version_value or version()
    f = frozen(v)
    objects = {r['row_id']:dict(entry_id=r['row_id'], name=r['raw_fields'].get('name'), source_role='source_row',
        source_status='included', members=[deepcopy(r)], raw_fields=r['raw_fields'], sources=r['sources'],issues=[]) for r in rows}
    result = freeze(v['output_schema']['result_contract'], objects, complete=True,
        generation=dict(kind='source_only', parse_run_id='synthetic-parse'),
        context=dict(general_run_id=f['run_id'], encounter_id='synthetic-encounter',version_id='synthetic-record'),version_id=f['skill_version_id'])
    result['packet_v2'] = {k:deepcopy(f[k]) for k in ('judgement_policy','answer_contract','fact_preparation','route_identity','runtime_config','skill_version_id','content_hash')}
    result['source_enumeration'] = dict(complete=True, decisions=[], counts={})
    result['snapshot_hash'] = digest({k:v for k,v in result.items() if k!='snapshot_hash'})
    return result


def preparation(rows):
    materials = [dict(kind='source_row',text=f'合成原行{n}',source=dict(source_ref=f'r{n}',source_kind='record',source_role='object',
        general_run_id='synthetic-run',encounter_id='synthetic-encounter',version_id='synthetic-record',parse_run_id='synthetic-parse',
        unit_id=f'u{n}',page_no=1,start=0,end=len(f'合成原行{n}')),object_ids=[r['row_id']],check_ids=[])
        for n,r in enumerate(rows,1)]
    materials.append(dict(kind='local_rule',text=TEXT,rule_id='rule_one',object_ids=[],check_ids=['c1','c2','c3']))
    from app.services.packet_v2_required_sources import select
    required = select(dict(objects=[dict(object_id=r['row_id'], members=[r]) for r in rows]),
        {'synthetic-background':dict(members=rows)})
    return dict(materials=materials,scope={},host_pairs={},coverage=dict(preparation_complete=True,gaps=[]), required_sources=required)


def answer(oid='o1', cid='c1', label='正常', scope='applicable', basis=None, reason='合成判断'):
    return dict(object_id=oid,check_id=cid,label=label,scope=scope,reason=reason,recommendation='',basis=basis or [])
