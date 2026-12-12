"""Read-only adapters of code owners. Never dispatch or resolve live resources."""
from __future__ import annotations

from copy import deepcopy
from typing import get_args

from app.schemas.general_authoring import AuthoringField
from app.schemas.runtime_capability_catalog import SourceKey
from app.schemas.skill_runs import BATCH_OBJECT_MAX
from app.services.general_workflow_v2_registry import MAX_ITERATION_ITEMS
from app.services.tool_runtime import patient_record_tool_catalog as patient_tools
from app.services.tool_runtime.reference_data_tools import (
    REFERENCE_DATA_TOOLS, SPECS as REFERENCE_SPECS, build_reference_tool,
)
from app.services.tool_runtime.search_skill_kb_tool import (
    SEARCH_SKILL_KB_SCHEMA, SEARCH_SKILL_KB_SPEC, build_search_skill_kb_runtime_tool,
)


INPUT_TEXT = {
    'text': ('短文本', '填写一小段文字。', '输入名称或关注范围。', '不用于上传文件。', '填写要检查的重点。'),
    'number': ('数字', '填写一个数值。', '输入数量等数值。', '不能把单位或说明混进数值。', '填写需要的条目数。'),
    'textarea': ('长文本', '填写多行文字。', '输入检查说明或整理要求。', '不替代病历中心的就诊绑定。', '粘贴需要整理的普通文字。'),
    'select': ('单项选择', '从声明的选项中选一个。', '范围事先已知时。', '不接受列表之外的值。', '选择关注剂量或疗程。'),
    'date': ('日期', '填写日历日期。', '输入日期范围。', '不能代表病历事件的精确时间。', '选择开始日期。'),
    'switch': ('开关', '填写是或否。', '控制一个明确的可选项。', '不能关闭宿主强制安全检查。', '选择是否附摘要。'),
    'encounter': ('一次就诊', '选择病历中心里的一次就诊，系统按选定的那一版病历检查。', '需要检查一份门诊或住院病历时。', '不能用上传的文件代替，也不能靠这项输入认定治疗对错。', '选择一次住院就诊，交给“检查一份病历”处理。'),
    'list<encounter>': ('就诊清单', '选择多次就诊，系统把每一份病历分别交给同一个检查能力，按系统并发设置同时检查几份，每份单独出报告。', f'批量检查多份病历时；批量病历检查最多选择{BATCH_OBJECT_MAX}次就诊，普通工作流一次最多处理{MAX_ITERATION_ITEMS}次。', '各份病历互不引用；不能用其他就诊的材料补齐当前病历。', '选择三次住院就诊，使用一个已发布的检查能力，分别取得三份报告。'),
}
TOOL_TEXT = {
    'patient_record_overview': ('需要先了解有哪些文书时。', '文书计数不能证明病历完整。', '查看本次就诊的文书目录。'),
    'patient_record_list_records': ('需要按分类取事实候选时。', '分类行和事实编号不能直接引用。', '查看诊断分类中的记录。'),
    'patient_record_search': ('需要按词找到相关病历位置时。', '搜索命中不能代替原文交付。', '搜索手术名称，再按页读原文。'),
    'patient_record_read_original': ('需要核对或引用指定原文时。', '不能默认通读全部病历；只引用实际交付区间。', '读取第3页的手术记录。'),
    'patient_record_qa': ('需要回答绑定病历的事实问题时。', '不作临床判断；缺口不代表事实不存在。', '询问病历里记录了哪些过敏信息。'),
    'patient_record_medication_list': ('需要核对医嘱或出院带药时。', '清单只是导航，部分交付不代表完整。', '列出医嘱，随后读取对应原文。'),
    'search_skill_kb': ('需要查找指南或说明书依据时。', '不能证明患者事实；相邻上下文不可引用。', '查询已绑定资料中的给药时机。'),
    'read_skill_kb_section': ('需读完整相关章节或续读时。', '未交付后文不可引用；只读绑定资料。', '从检索片段定位，按continuation续读本节。'),
    'check_drug_interactions': ('需要核对两药之间有无相互作用时。', '药名未映射或库不可用是“未能核对”，不能当成没有相互作用。', '核对同一处方里各药两两之间的相互作用。'),
    'read_drug_label': ('需要读药品说明书某几节原文时。', '只查说明书数据包；本院说明书用资料检索读取；“仅成分一致”不是同一产品。', '读取某药说明书的用法用量与禁忌。'),
}
HOST_TOOL_LABELS = {'search_skill_kb': '检索能力知识库', 'read_skill_kb_section': '读完整一节 / 续读',
                    'check_drug_interactions': '查药物相互作用', 'read_drug_label': '查说明书数据包'}
NODE_TEXT = {
    'document_prepare': ('整理绑定长文档时。','只处理已冻结、有权限的章节/页段。','冻结完整原文单元覆盖与结构缺口。'),
    'document_merge': ('汇总逐段子结果时。','不能提升子结果的依据状态。','按原文位置合并封存行并登记逐段完成。'),
    'table_prepare': ('已确认列对应的CSV/XLSX需要逐行或按用户分组键审核时。', '不能猜测空分组键或把输入当作判断依据。', '确定性准备完整审核对象；旧PPI模式保持处方还原。'),
    'table_review_result': ('核验表格审核对象的结构化结论时。', '不能用未交付原文或跨对象来源支持问题结论。', '无真实返回依据的硬结论降为需人工。'),
    'start_input': ('收集一次运行的表单或上传文件时。', '不提供病历中心的就诊绑定。', '让用户上传要整理的文档。'),
    'document_extract': ('需要从已上传文件取文本时。', '抽出的文字不自动证明完整或医学正确。', '读取上传的说明文件。'),
    'grounded_structure_extract': ('需要可回查原文的结构化事实时。', '不把普通检索自动变成结构化抽取。', '从上传文件提取带出处的字段。'),
    'knowledge_retrieval': ('需要在所选可读资料中检索时。', '检索命中不等于已经采用或证明结论。', '从选定指南中查找相关段落。'),
    'llm': ('需要根据已交付内容生成或判断时。', '模型生成不替代证据检查或人工临床审核。', '根据上游资料写一段说明。'),
    'template_transform': ('需要按固定文字模板拼接结果时。', '不作新的事实判断。', '把标题和正文拼成一段文本。'),
    'list_operator': ('需要筛选、去重或排序列表时。', '不把筛选结果当成临床判断。', '按名称排序并取前十条。'),
    'skill': ('需要复用一个已发布且可运行的能力时。', '不能调用未发布或无权访问的能力。', '把上游内容交给已发布的整理能力。'),
    'condition': ('需要按确定的业务条件分支时。', '条件命中不证明医学结论正确。', '按数量是否为零选择分支。'),
    'merge': ('需要汇合多个步骤的结果时。', '汇合不会消除冲突或新增证据。', '将两个列表的结果汇总。'),
    'iteration': ('需要对列表逐项处理时。', '不支持无上限循环或嵌套迭代。', '逐条整理列表中的文字。'),
    'external_action': ('需要调用信息中心已配置的操作时。', '不能自填任意地址或绕过写前确认。', '使用一个已验收的外部查询操作。'),
    'output': ('需要决定最终展示文字、结构或文件时。', '展示成功不代表业务结果通过验收。', '返回正文和生成的文件。'),
}
NODE_CATEGORY = {
    'document_prepare': 'material', 'document_merge': 'computation',
    'table_prepare': 'material', 'table_review_result': 'computation',
    'start_input': 'input', 'document_extract': 'material', 'grounded_structure_extract': 'material',
    'knowledge_retrieval': 'knowledge', 'llm': 'judgement', 'template_transform': 'computation',
    'list_operator': 'computation', 'skill': 'judgement', 'condition': 'judgement',
    'merge': 'computation', 'iteration': 'computation', 'external_action': 'output', 'output': 'output',
}


def _definition(source, item, identity, category, kind, label, text, boundary, binding, legacy_view=None, legacy=None, **extra):
    return dict(source_key=SourceKey(source_id=source, item_id=item), id=identity, category=category,
                kind=kind, label=label, explanation=dict(zip(('what', 'when', 'when_not', 'example'), text)),
                evidence_boundary=boundary, binding=binding, legacy_view=legacy_view,
                legacy_payload=deepcopy(legacy or {}), **extra)


def _binding(identity, *, reason=None, prerequisites=(), **fields):
    return dict(id=identity, availability=dict(available=reason is None, reasons=[reason] if reason else [],
                prerequisites=list(prerequisites)), **fields)


# These are protocol/material guarantees, not aliases of a legacy template or
# tools exposed to the model. Identity includes the selected packet runtime.
PACKET_V2_CAPABILITIES = (
    ('record_source_rows', 'input.record_source_rows', 'check_items/v1', 'input',
     'output_schema.result_contract.object_collection', '逐条原始记录',
     '每条核准来源行独立进入对象分母；缺字段和未知值保留。',
     'app.services.patient_record_snapshots', 'enumerate_source_rows'),
    ('per_check_packet/v2', 'guarantee.per_check_packet', 2, 'judgement',
     'packet_execution', '逐对象检查包 v2',
     '按对象携带全部检查项，保留唯一标签、分层依据、未完成和一次补问。',
     'app.services.per_check_packet_service', 'run'),
    ('fact_preparation/v1', 'material.record.fact_preparation', 1, 'material',
     'material_plan.fact_preparation.columns', '病程栏目整理',
     '只整理声明的自由文本目录；签封整理保留原文、否定、更正和来源。',
     'app.services.packet_narrative_runtime', 'prepare'),
    ('fixed_calculation/v1', 'material.record.fixed_calculation', 1, 'material',
     'material_plan.fact_preparation.calculation_plan', '固定计算',
     '按已确认的口径计算日期、分段与汇总，保留原文出处和局部缺口。',
     'app.services.packet_fixed_calculation', 'prepare'),
    ('background_source_rows', 'material.record.background_source_rows', 1, 'material',
     'material_plan.fact_preparation.source_sets', '背景原始行',
     '按声明类型完整读取背景原行；背景不增加检查对象。',
     'app.services.packet_v2_input', 'prepare'),
    ('original_pages', 'material.record.original_pages', 1, 'material',
     'material_plan.blocks', '病历原文页',
     '按声明的文书范围读取完整原文及续页，保留来源和未完成缺口。',
     'app.services.per_check_packet_record_context', 'RecordContext.prepare'),
)


def packet_v2_definitions(reason):
    import importlib
    result = []
    for item, identity, version, category, slot, label, what, module, handler in PACKET_V2_CAPABILITIES:
        owner = importlib.import_module(module)
        for part in handler.split('.'):
            owner = getattr(owner, part, None)
        # Owner functions are inspected, never invoked by discovery.
        item_reason = reason or (None if callable(owner) else 'runtime_handler_unavailable')
        boundary = '只保证来源、交付、覆盖和回读合同；不证明临床正确，不授予病历、资料或模型路由权限。'
        result.append(_definition('packet_v2', item, identity, category, 'guarantee', label,
            (what, '病历原始行走 per_check_packet/v2 时。', '不能用旧模板、旧变体或合成试跑代替本绑定的真实验收。', '逐条检查用药或检验记录，其他记录作为背景。'),
            boundary, _binding(identity + ':per_check_packet/v2', reason=item_reason,
                variant='per_check_packet_v2',
                prerequisites=['encounter', 'approved_packet_route'], runtime_mode='deep_agent',
                protocol='tool_runtime_v1', adapter='per_check_packet/v2', selectable_as=[slot],
                effect='read', required_context=['encounter'],
                parameters={'owner': module + '.' + handler, 'contract': item},
                outputs={'description': what}, evidence_boundary=boundary),
            version=version, variant='per_check_packet_v2'))
    return result


def read_definitions(*, settings, role, access_profile, conn=None):
    from app.services.patient_record_result_contract import authoring_format_statement
    from app.services.patient_record_output_budget import BUDGETS
    from app.services.tool_runtime.registry import build_runtime_tool_set
    from app.services.tool_runtime.run_tool_context import RunToolContext
    from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
    from app.services.material_blocks.registry import DEFINITIONS, block_budgets
    from app.services.material_blocks.templates import TEMPLATES
    from app.services.general_workflow_v2_registry import NODE_SPECS, MAX_ITERATION_ITEMS, build_safe_node_catalog
    from app.services.general_workflow_v2_executors import NODE_EXECUTORS

    reason = ('general_engine_disabled' if not settings.feature_general_engine else
              'tool_runtime_disabled' if not settings.deep_agent_tool_runtime_enabled else
              'runtime_run_permission_required' if role not in ('admin', 'dev', 'member') or access_profile == 'chat_first' else None)
    workflow_reason = ('general_engine_disabled' if not settings.feature_general_engine else
                       'workflow_v2_disabled' if not settings.feature_general_workflow_v2 else
                       'runtime_run_permission_required' if role not in ('admin', 'dev', 'member') or access_profile == 'chat_first' else None)
    run_ctx = RunToolContext('catalog', 'catalog', False, encounter_context={
        'general_run_id': 'catalog', 'user_id': 'catalog', 'encounter_id': 'required', 'version_id': 'required'})
    dispatch = SandboxDispatchContext(None, [], [], lambda **_: None, {},
        {'runtime_adapter': 'deep_agent', 'execution_protocol': 'tool_runtime_v1'}, host_conn=conn if conn is not None else object())
    from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
    dispatch.knowledge_receipt_registry = HostReceiptRegistry(request_id='catalog', scope=SCOPE_SKILL_KB, run_id='catalog')
    specs, builders = patient_tools.tool_specs(), patient_tools.tool_catalog()
    kb = build_search_skill_kb_runtime_tool(conn, skill_id='catalog', user_id='catalog', is_admin=False,
        kb_scope=None, linearrag_trace=[], bound_doc_ids=['required-readable-reference'])
    specs.append(SEARCH_SKILL_KB_SPEC)
    if kb:
        builders[SEARCH_SKILL_KB_SPEC.name] = kb
    from app.services.tool_runtime.read_skill_kb_section_tool import SPEC, build_read_skill_kb_section_tool
    specs.append(SPEC)
    builders[SPEC.name] = build_read_skill_kb_section_tool(conn, receipt_minter=lambda _: None)
    for name in sorted(REFERENCE_DATA_TOOLS):
        specs.append(REFERENCE_SPECS[name])
        builders[name] = build_reference_tool(name)
    packet_definitions = packet_v2_definitions(reason)
    # The original-pages block has one entry and two independently reviewed
    # bindings. Its legacy material-plan proof must never approve packet v2.
    packet_original = next(d for d in packet_definitions if d['id'] == 'material.record.original_pages')
    result = [d for d in packet_definitions if d is not packet_original]
    for spec in specs:
        tool = patient_tools.CATALOG.get(spec.name)
        host_schema = builders[spec.name].schema['function'] if not tool else None
        label = tool.label if tool else HOST_TOOL_LABELS[spec.name]
        description = tool.description if tool else host_schema['description']
        params = tool.parameters if tool else host_schema['parameters']
        required = list(spec.required_context) + ([] if tool or spec.name in REFERENCE_DATA_TOOLS else ['readable_bound_references'])
        boundary = description if tool else '只引用实际返回的 content 与宿主来源回执；parent_context 不可引用，来源身份不证明临床正确。'
        item_reason = reason
        try:
            built = build_runtime_tool_set([spec], builders, run_ctx=run_ctx, dispatch_ctx=dispatch)
            schema_names = [s['function']['name'] for s in built.schemas]
            if spec.name not in schema_names or not callable(built.executors.get(spec.name)):
                item_reason = 'runtime_handler_unavailable'
        except ValueError:
            item_reason = 'runtime_handler_or_authority_unavailable'
        identity = 'tool.' + spec.name
        legacy = dict(id=spec.name, label=label, description=description, required_context=required,
            required_input_types=['encounter'] if tool else [], runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1', effect=spec.access, evidence_boundary=boundary)
        result.append(_definition('tool_runtime', spec.name, identity, 'material' if tool else 'knowledge', 'tool', label,
            (description, *TOOL_TEXT[spec.name]), boundary,
            _binding(identity + ':deep_agent', reason=item_reason, prerequisites=required, runtime_mode='deep_agent',
                     protocol='tool_runtime_v1', tool_name=spec.name, effect=spec.access, required_context=required,
                     selectable_as=['tool_runtime_tools'], gate_refs=['guarantee.tool_authority', 'guarantee.encounter_binding'] if tool else ['guarantee.tool_authority', 'guarantee.kb_citation_audit'],
                     inputs=legacy['required_input_types'], parameters=deepcopy(params), outputs={'description': '宿主限量交付的工具结果与来源回执'},
                     budgets={'max_output_bytes': BUDGETS[spec.name]} if tool else {}, evidence_boundary=boundary),
            'tools', legacy, metadata_gaps=['output_schema_not_exported_by_owner']))
    for value in get_args(AuthoringField.model_fields['type'].annotation):
        label, *text = INPUT_TEXT[value]
        description = ('一次就诊的固定有效病历版本，由宿主授权。' + authoring_format_statement()) if value == 'encounter' else text[0]
        identity = 'input.' + value
        boundary = '输入不是可引用证据；就诊由宿主授权并固定版本。' if value == 'encounter' else '用户输入不自动成为已核验的事实或证据。'
        result.append(_definition('runtime_authoring', 'input:' + value, identity, 'input', 'input_type', label, text, boundary,
            _binding(identity + ':authoring', reason=reason if value == 'encounter' else None,
                     runtime_mode='deep_agent' if value == 'encounter' else None,
                     protocol='tool_runtime_v1' if value == 'encounter' else None,
                     gate_refs=['guarantee.encounter_binding'] if value == 'encounter' else [],
                     selectable_as=['input_schema.fields'], inputs={'field_type': value}, outputs={'field_type': value}, evidence_boundary=boundary),
            'input_types', dict(id=value, input_only=value == 'encounter', description=description)))
        if value == 'encounter':
            # One identity, two runtime bindings; the new input/value keys are
            # aliases, not another accepted copy of the single-record input.
            result[-1]['bindings'] = [result[-1].pop('binding'), _binding(
                identity + ':workflow_v2', reason=workflow_reason,
                runtime_mode='general_workflow_v2', protocol='general_workflow_v2',
                selectable_as=['workflow_v2.start_input.fields', 'workflow_v2.value_types'],
                gate_refs=['guarantee.encounter_binding'],
                inputs={'field_type': value}, outputs={'value_type': value}, evidence_boundary=boundary)]
    value='file'
    result.append(_definition('input_value_types','input:file','input.file','input','input_type','运行时文件',
        ['上传运行时资料。','表格审核上传CSV或XLSX。','文件须通过本次访问权限检查。','确认列对应后逐对象审核。'],
        '输入不自动成为已核验的依据。',
        _binding('input.file:workflow_v2',reason=workflow_reason,runtime_mode='general_workflow_v2',protocol='general_workflow_v2',
            selectable_as=['workflow_v2.start_input.fields'],inputs={'field_type':'file'},outputs={'value_type':'file'},evidence_boundary='文件仅作为输入；判断依据须真实返回并核验。')))
    value = 'list<encounter>'
    identity = 'input.' + value
    label, *text = INPUT_TEXT[value]
    boundary = '选择清单不代表已检查病历；每次就诊仍须核对访问权限和选定的病历版本，报告仍待药师审核。'
    result.append(_definition('input_value_types', 'input:' + value, identity, 'input', 'input_type', label, text, boundary,
        _binding(identity + ':workflow_v2', reason=workflow_reason,
                 runtime_mode='general_workflow_v2', protocol='general_workflow_v2',
                 selectable_as=['workflow_v2.start_input.fields'], gate_refs=['guarantee.encounter_binding'],
                 inputs={'field_type': value}, outputs={'value_type': value},
                 budgets={'max_items': MAX_ITERATION_ITEMS}, evidence_boundary=boundary)))
    for block in DEFINITIONS:
        legacy = block.catalog()
        identity = 'material.' + block.id
        item_reason = reason or (None if callable(block.executor) else 'runtime_handler_unavailable')
        result.append(_definition('material_blocks', block.id, identity, legacy['category'], 'block', block.label,
            (block.description, block.when_to_use, block.when_not_to_use, block.example), legacy['evidence_boundary'],
            _binding(identity + ':material_plan', reason=item_reason, prerequisites=[block.input_type],
                     runtime_mode='deep_agent', protocol='tool_runtime_v1', adapter='material_plan_v1',
                     effect='none' if block.kind == 'computation' else 'read', required_context=[block.input_type],
                     selectable_as=['material_plan.blocks'], gate_refs=['guarantee.patient_record_report_gate'],
                     inputs=[block.input_type], parameters=deepcopy(block.parameters), outputs=legacy['output_shape'],
                     budgets=block_budgets(block), evidence_boundary=legacy['evidence_boundary']),
            'material_blocks', legacy, version=block.version,
            dependencies=['tool.' + name for name in block.dependencies] + ['material.' + name for name in block.requires]))
        if identity == packet_original['id']:
            result[-1]['bindings'] = [result[-1].pop('binding'), packet_original['binding']]
    for template in TEMPLATES:
        legacy = template.catalog(privileged=True)
        identity = 'template.' + template.id
        binding_id = identity + ':v' + str(template.version) + ':' + template.variant
        boundary = '仅检查实际交付材料；来源与覆盖核对不证明临床判断正确，临床提示待药师审核。'
        result.append(_definition('material_templates', template.id + '/v' + str(template.version) + '/' + template.variant,
            identity, 'judgement', 'template', template.label,
            (template.description, template.when_to_use, template.when_not_to_use, template.example), boundary,
            _binding(binding_id, reason=reason, prerequisites=['encounter'], runtime_mode='deep_agent',
                     protocol='tool_runtime_v1', adapter='material_plan_v1', effect='read', required_context=['encounter'],
                     selectable_as=['template'], gate_refs=['guarantee.encounter_trial_publish', 'guarantee.patient_record_report_gate'],
                     inputs=legacy['input_schema'], outputs=legacy['output_schema'], budgets=legacy['limits'], evidence_boundary=boundary),
            'templates', legacy, version=template.version, variant=template.variant,
            dependencies=['material.' + block['block'] for block in template.blocks],
            composition={'material_plan': legacy['default_material_plan'], 'judgement_instructions': legacy['judgement_instructions']}))
    workflow_contract = deepcopy(build_safe_node_catalog())
    for legacy in workflow_contract.pop('nodes'):
        name = legacy['type']
        spec = NODE_SPECS[name]
        identity = 'workflow.' + name
        from app.services.general_workflow_v2_registry import AUTHORABLE_NODE_TYPES
        node_reason = workflow_reason or ('runtime_handler_unavailable' if not callable(NODE_EXECUTORS.get(name)) else None)
        boundary = ('返回宿主检索交付的来源；命中、结构和展示不证明临床正确。' if name in ('knowledge_retrieval', 'grounded_structure_extract') else
                    '保留上游来源边界；本步骤不自行新增可引用原文或证明临床正确。')
        required = {'knowledge_retrieval': ['readable_knowledge_scope'], 'skill': ['published_runnable_skill'],
                    'external_action': ['ready_operation_binding']}.get(name, [])
        result.append(_definition('workflow_v2', name, identity, NODE_CATEGORY[name], 'node', spec.user_label,
            (spec.user_description, *NODE_TEXT[name]), boundary,
            _binding(identity + ':v' + str(spec.node_version), reason=node_reason, prerequisites=required,
                     runtime_mode='general_workflow_v2', protocol='general_workflow_v2', node_type=name,
                     effect=spec.side_effect, required_context=required, selectable_as=['workflow_v2.nodes'] if name in AUTHORABLE_NODE_TYPES else [],
                     inputs={'ports': legacy['input_ports']}, parameters=legacy['config_schema'], outputs=legacy['output_schema'],
                     budgets=legacy['limits'], gate_refs=['guarantee.knowledge_receipt'] if name in ('llm', 'knowledge_retrieval') else [], evidence_boundary=boundary),
            'nodes', legacy, version=spec.node_version))
    # Directory theme only: every original profile and its limits remain exact.
    from app.services import agent_controlled_excerpt_contract_service as excerpts
    profiles = sorted({v for k, v in vars(excerpts).items() if k.endswith('CONTRACT_VERSION') and
                       isinstance(v, str) and v.startswith('default-agent-')}, key=lambda v: int(v.rsplit('/v', 1)[1]))
    identity = 'guarantee.controlled_document_evidence'
    boundary = '受控读资料保证来源交付与复核边界；不证明临床正确。各版本不可互换，普通作者不能指定旧版本。'
    bindings = []
    for profile in profiles:
        bindings.append(_binding(identity + ':' + profile, prerequisites=['bound_document_chat_context'],
            runtime_mode='default_chat_agent', profile=profile, selectable_as=[], effect='read',
            gate_refs=['guarantee.knowledge_receipt'], required_context=['bound_document_chat_context'],
            parameters=deepcopy(excerpts.controlled_contract_policy(profile)),
            budgets=deepcopy(excerpts.controlled_contract_limits(profile)), evidence_boundary=boundary))
    result.append(dict(source_key=SourceKey(source_id='source_contract_profiles', item_id=profiles[0]),
        id=identity, category='guarantee', kind='guarantee', label='受控读资料底线',
        explanation=dict(what='宿主限制读取量，记录实际交付的来源，并按各版本要求复核后交付。',
            when='通过受控文档会话读取资料时。', when_not='不能用旧版本替换当前契约，也不能关闭宿主检查。',
            example='读指定资料片段，核对来源和缺口后交付。'), evidence_boundary=boundary,
        bindings=bindings, legacy_view=None, legacy_payload={}))
    return result, workflow_contract


def registered_source_keys():
    """Unfiltered live keys. Flags and actors must never reduce coverage."""
    from app.services.material_blocks.registry import DEFINITIONS
    from app.services.material_blocks.templates import TEMPLATES
    from app.services.general_workflow_v2_registry import NODE_SPECS, BASE_TYPES, START_FIELD_TYPES
    result = [SourceKey(source_id='packet_v2', item_id=item[0]) for item in PACKET_V2_CAPABILITIES]
    result.extend(SourceKey(source_id='tool_runtime', item_id=name) for name in patient_tools.CATALOG)
    result.append(SourceKey(source_id='tool_runtime', item_id=SEARCH_SKILL_KB_SPEC.name))
    result.append(SourceKey(source_id='tool_runtime', item_id='read_skill_kb_section'))
    result.extend(SourceKey(source_id='tool_runtime', item_id=name) for name in sorted(REFERENCE_DATA_TOOLS))
    result.extend(SourceKey(source_id='runtime_authoring', item_id='input:' + t) for t in get_args(AuthoringField.model_fields['type'].annotation))
    result.extend(SourceKey(source_id='runtime_authoring', item_id=name) for name in [*patient_tools.CATALOG, SEARCH_SKILL_KB_SPEC.name])
    result.extend(SourceKey(source_id='material_blocks', item_id=b.id) for b in DEFINITIONS)
    result.extend(SourceKey(source_id='material_templates', item_id=t.id + '/v' + str(t.version) + '/' + t.variant) for t in TEMPLATES)
    result.extend(SourceKey(source_id='workflow_v2', item_id=name) for name in NODE_SPECS)
    result.extend(SourceKey(source_id='input_value_types', item_id='input:' + t) for t in START_FIELD_TYPES)
    result.extend(SourceKey(source_id='input_value_types', item_id='value:' + t) for t in BASE_TYPES)
    from app.services import agent_controlled_excerpt_contract_service as excerpts
    result.extend(SourceKey(source_id='source_contract_profiles', item_id=v) for k, v in vars(excerpts).items()
                  if k.endswith('CONTRACT_VERSION') and isinstance(v, str) and v.startswith('default-agent-'))
    return result


def assert_source_coverage(keys, policy):
    covered = {decision.source_key.key() for decision in policy.decisions}
    missing = sorted(key.key() for key in keys if key.key() not in covered)
    if missing:
        raise ValueError('uncovered catalog source keys: ' + ', '.join(missing))


def read_resource_definitions(conn, *, user_id, role):
    """Actor-safe live instances, not a frozen snapshot allowlist or new grant."""
    from app.services.general_workflow_v2_studio_projection import read_workflow_v2_resource_definitions
    from app.services.managed_external_connection_service import build_operation_catalog
    from app.services.runtime_capability_catalog_service import operation_identity

    if role not in ('admin', 'dev', 'member'):
        return []
    resources = read_workflow_v2_resource_definitions(conn, user_id=user_id, is_admin=role == 'admin')
    result = []
    for view, kind in (('documents', 'document'), ('collections', 'collection'), ('capabilities', 'skill')):
        for item in resources[view]:
            resource_id = item['skill_id'] if kind == 'skill' else item['id']
            identity = 'resource.' + kind + '.' + resource_id
            ready = item.get('callable') if kind == 'skill' else item.get('ready')
            reason = None if ready else item.get('reason_code') or item.get('not_callable_reason') or 'resource_not_ready'
            boundary = '只能使用当前有权读取且已就绪的资源；可选不代表已读取、已引用或临床正确。'
            definition = _definition('workflow_resources', kind + ':' + resource_id, identity,
                'judgement' if kind == 'skill' else 'knowledge', 'resource', item['display_name'],
                ('调用已发布能力。' if kind == 'skill' else '读取或检索选定资料。',
                 '需要复用这个资源时。', '未就绪、权限撤回或内容不适用时不可使用。',
                 '从目录中选择这个资源，再由宿主核对当前版本与权限。'), boundary,
                _binding(identity + ':live', reason=reason, runtime_mode='general_workflow_v2',
                    protocol='general_workflow_v2', resource_ref={'kind': kind, 'id': resource_id},
                    selectable_as=['workflow_v2.skill' if kind == 'skill' else 'workflow_v2.knowledge'],
                    inputs=item.get('input_fields', {}), outputs={'description': '宿主按当前资源版本交付的结果'},
                    evidence_boundary=boundary), view, item,
                version=item.get('version_id') or 'live_resource_contract_v1',
                metadata_gaps=['real_data_acceptance_not_registered'])
            definition['source_key'] = SourceKey(source_id='workflow_resources', item_id=kind + ':' + resource_id, environment='actor_live')
            result.append(definition)
    for connection in build_operation_catalog(conn).get('connections', []):
        for operation in connection['operations']:
            connection_id, operation_id = connection['connection_id'], operation['operation_id']
            identity = operation_identity(connection_id, operation_id)
            boundary = '外部结果来自已配置的连接；写入仍需原授权与确认，返回字段不自动成为临床证据。'
            definition = _definition('workflow_resources', identity, identity,
                'material' if operation['effect'] == 'read' else 'output', 'resource', operation['display_name'],
                ('执行信息中心配置的外部操作。', '需要获取外部资料或交付结果时。',
                 '连接未就绪或缺少写入授权时不可使用。', '从已检查的连接中选择一个操作。'), boundary,
                _binding(identity + ':live', runtime_mode=None, connection_id=connection_id,
                    operation_id=operation_id, effect=operation['effect'], selectable_as=['external_operations'],
                    inputs=operation.get('request_fields', []), outputs=operation.get('response_fields', []), evidence_boundary=boundary),
                'operations', dict(**operation, connection_id=connection_id, connection_display_name=connection['display_name']),
                metadata_gaps=['real_data_acceptance_not_registered'])
            definition['source_key'] = SourceKey(source_id='workflow_resources', item_id=identity, environment='actor_live')
            result.append(definition)
    return result
