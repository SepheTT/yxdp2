"""B1 checkpoint -> confirmed, deterministic v2 candidate.

No model, business vocabulary, source enumeration algorithm or execution loop.
Server capability inputs are owned by the source/runtime adapters, never the DTO.
"""
from copy import deepcopy
from functools import cache
import hashlib
import json
from uuid import uuid4

from app.schemas.authoring_form import BridgeConfirmation
from app.services.result_display import STATUS_LABELS, display_for
from app.services.skill_brief import digest

VERSION = 'authoring_runtime_bridge/v1'
CONTRACT = 'per_check_packet/v2'
RULES_PATH = 'references/authoring-rules.md'
PRESERVE = ['肯定与否定', '条件与适用边界', '时间与先后', '计划与已发生的区别', '冲突与更正', '原文出处']
CATEGORY_LABELS = {code: STATUS_LABELS[code] for code in ('no_concern', 'issue', 'manual_required')}
C8_INDEPENDENT_CONFLICT = '“每条原始记录独立出结果”与“相关记录合在一起判断”冲突。请重新确认判断单位。'


def fail(code, message, status=409, **detail):
    from app.services.authoring_form_service import AuthoringFormError
    raise AuthoringFormError(code, status, detail=dict(code=code, message=message, **detail))


def stable_id(kind, value):
    return kind + '_' + hashlib.sha256(value.encode()).hexdigest()[:24]


def core_answers(checkpoint):
    rows = checkpoint.get('core_rules') or []
    if len(rows) != 10 or {r.get('key') for r in rows} != {'C' + str(i) for i in range(1, 11)}:
        fail('bridge_checkpoint_invalid', '请先保存完整草稿。')
    return {r['key']: deepcopy(r.get('effective_answer') or r['core_answer']) for r in rows}


def effective_checkpoint_hash(checkpoint):
    """Ignore edit/confirmation timestamps and unadopted candidate writing."""
    values = dict(body=checkpoint['body'], core=core_answers(checkpoint),
        # Effective advanced/supplement text and its scope are already in body.
        # Receipt timestamps must not manufacture a different runtime version.
        supplements=[r['adopted_text'] for r in checkpoint.get('supplements', [])],
        general=checkpoint['general_policy_binding'], platform=checkpoint['platform_policy_binding'],
        references=checkpoint.get('reference_bindings', []), metadata=checkpoint['metadata_hash'])
    if 'original_digest' in checkpoint:
        values.update(original_digest=checkpoint['original_digest'], display=checkpoint['display'],
                      declarations=checkpoint['declarations'])
    return digest(values)


def source_map(capabilities):
    sources = capabilities.get('sources') or []
    if not sources or len({s['id'] for s in sources}) != len(sources):
        fail('bridge_source_unavailable', '当前没有可用于逐条检查的来源。', 503)
    for s in sources:
        if (not s.get('data_types') or (s.get('target_supported', True) and not s.get('name_field')) or s.get('object_unit') != 'source_row'
                or not s.get('unit_label') or not s.get('label')):
            fail('bridge_source_unavailable', '这类材料还不能按你要求的单位逐条检查。草稿已保留。', 503)
    return {s['id']: s for s in sources}


def capabilities_hash(capabilities):
    # Includes approved runtime profile; its contents are not editable/displayed to authors.
    source_map(capabilities)
    scope = capabilities.get('narrative_scope') or {}
    if 'pdf_document_types' in scope:
        # New choices are validated live and bound by the column confirmation.
        # Keep the identity of the existing default and its saved confirmations.
        capabilities = dict(capabilities, narrative_scope={k:v for k,v in scope.items() if k != 'pdf_document_types'})
    return digest(capabilities)


def effective_confirmation(confirmation, checkpoint=None):
    value=deepcopy(confirmation)
    value.pop('checkpoint_id', None)
    if value['target']['mode']=='all' and not value.get('calculation_plan'):
        value['target'].update(exact_names=[],sample_version_ids=[])
    if value.get('background_mode') is not None and checkpoint is not None:
        requirement = core_answers(checkpoint)['C4']
        value['background_author_requirement'] = {key:deepcopy(requirement[key]) for key in ('facts','limit','overview')}
    return value


def uses_record_text(standard):
    return standard['mode'] == 'input' or standard['mode'] == 'combined' and 'input' in standard['parts']


def _declare_lookup(lookups, standard, check_id, target, segment, aspect_label):
    """One lookup per adapter and section set; the target source fixes the field bindings."""
    from app.services import reference_lookup
    choice = standard.get('package') or {}
    try:
        owner = reference_lookup.adapter(choice.get('adapter') or '')
    except ValueError:
        fail('bridge_reference_lookup_unavailable', f'“{aspect_label}”选择的数据包在当前环境不可用，请重新选择。', 422)
    bindings = owner.bindings_for(target['id']) or {}
    sections = list(dict.fromkeys(choice.get('sections') or []))
    description = reference_lookup.declaration_description(owner)
    try:
        if bindings:
            reference_lookup.validate_declaration(owner, bindings, sections, [target])
        else:
            reference_lookup.validate_sections(description, sections)
    except ValueError as exc:
        fail('bridge_reference_lookup_invalid', f'“{aspect_label}”的数据包配置无效。{exc}。', 422)
    key = digest([choice['adapter'], sections, bindings])
    entry = lookups.get(key)
    if entry is None:
        label = description['label']
        text = (f'对每条检查记录按名称查「{label}」，取：' + '、'.join(sections)
                + '。查不到或需先确认时就地说明，不据此认定没有相关规定。' if bindings else
                reference_lookup.UNBOUND_NOTICE + '。' + reference_lookup.UNBOUND_ADVICE)
        entry = lookups[key] = dict(id=stable_id('lookup', key), adapter=choice['adapter'],
                                    matching_policy=reference_lookup.POLICY if bindings else reference_lookup.UNBOUND_POLICY,
                                    field_bindings=dict(bindings), sections=sections, check_ids=[],
                                    standalone_check_ids=[], source_locator=segment('按名称查数据包', text))
    entry['check_ids'].append(check_id)
    if standard['mode'] == 'package':
        entry['standalone_check_ids'].append(check_id)


def propose(checkpoint, capabilities, *, source_id=None, required_source_ids=()):
    a = core_answers(checkpoint)
    aspects = a['C1']['aspects']
    standards = {s['aspect_id']: s for s in a['C3']['standards']}
    refs = {r['file_id']: r for r in checkpoint.get('reference_bindings', [])}
    columns, ambiguous = [], []
    for aspect in aspects:
        standard = standards[aspect['id']]
        purpose = [standard['method'], standard['note'], a['C4']['facts'], a['C4']['limit']]
        for fid in standard['file_ids']:
            ref = refs[fid]
            purpose.append('所用资料：《' + ref['name'] + '》。' + standard['method'])
            if standard['mode'] == 'combined':
                ambiguous.append(dict(aspect_id=aspect['id'], aspect_label=aspect['label'], file_id=fid,
                    name=ref['name'], authored_usage=standard['method']))
        if uses_record_text(standard):
            # Course-note columns serve a standard that reads what the record
            # says; an order checked against a document or the author's own rule
            # needs none. The author can still add one.
            columns.append(dict(id=stable_id('column', aspect['id']), title=aspect['label'] + '相关记载',
                purpose='\n'.join(p for p in purpose if p.strip()), aspect_ids=[aspect['id']]))
    sources = list(source_map(capabilities).values())
    # Only a single supported category is unambiguous. Multiple categories require author choice.
    targets = [s for s in sources if s.get('target_supported', True)]
    if source_id is not None and source_id not in {s['id'] for s in targets}:
        fail('bridge_source_changed', '请先选择当前支持的记录类别。', 422)
    source_id = source_id or (targets[0]['id'] if len(targets) == 1 else None)
    # Only explicit, already confirmed category bindings can broaden the first
    # same-category suggestion. C4 prose is shown to the author, never classified.
    if not set(required_source_ids) <= {s['id'] for s in sources if s.get('background_supported', True)}:
        fail('bridge_source_changed', '已确认的参考记录类别已经变化，请重新核对。')
    supported = source_id and next(s for s in sources if s['id']==source_id).get('background_supported', True)
    background = (list(dict.fromkeys([source_id, *required_source_ids])) if supported
        else (list(required_source_ids) or None) if source_id else None)
    from app.services import reference_lookup
    from app.services.authoring_light import GENERAL_RESULT_CATEGORIES, record_defaults
    lookup_adapters = reference_lookup.adapters()
    result_rule = next(r for r in checkpoint['core_rules'] if r['key'] == 'C10')
    # The platform's own three result words carry their category; author words still need one.
    general = {x['id']: x['word'] for x in record_defaults(dict(core_answers=a))['C10']['labels']}
    label_categories = GENERAL_RESULT_CATEGORIES if result_rule.get('confirmed_by') == 'system' else {
        x['id']: GENERAL_RESULT_CATEGORIES[x['id']] for x in a['C10']['labels'] if general.get(x['id']) == x['word']}
    confirmation = BridgeConfirmation(checkpoint_id=checkpoint['checkpoint_id'], capabilities_hash=capabilities_hash(capabilities),
        target=dict(source_id=source_id), background_source_ids=background, columns=columns,
        label_categories=label_categories).model_dump(mode='json')
    return dict(confirmation=confirmation, aspects=aspects, labels=a['C10']['labels'],
        reference_questions=ambiguous, object_requirement=a['C2'], records_requirement=a['C4'],
        sources=[{**{k: s[k] for k in ('id', 'label', 'unit_label')}, 'target_supported':s.get('target_supported', True),
            **({'source_kind':'pdf'} if s.get('source_kind') == 'pdf' else {}),
            **({'background_supported':False} if s.get('background_supported') is False else {}),
            'reference_package_warnings': {
                key: reference_lookup.UNBOUND_NOTICE + '。' + reference_lookup.UNBOUND_ADVICE
                for key, owner in lookup_adapters.items() if not owner.bindings_for(s['id'])
            }} for s in sources],
        narrative_scope=deepcopy(capabilities.get('narrative_scope')), categories=CATEGORY_LABELS)


def validate_confirmation(checkpoint, confirmation, capabilities, *, complete=False, target_suggestion=None):
    c = BridgeConfirmation.model_validate(confirmation).model_dump(mode='json')
    if c['checkpoint_id'] != checkpoint['checkpoint_id'] or c['capabilities_hash'] != capabilities_hash(capabilities):
        fail('bridge_source_changed', '选用的材料已经变化，请重新查看后再生成。')
    a, sources = core_answers(checkpoint), source_map(capabilities)
    if (checkpoint.get('declarations') or {}).get('independent') is True and a['C8']['mode'] == 'combined':
        fail('workspace_requirements_unconfirmed', C8_INDEPENDENT_CONFLICT, 422)
    from app.services import authoring_workspace_calculation as calculation
    combined = calculation.requested(checkpoint)
    plan = c.get('calculation_plan')
    if (combined and a['C8']['mode'] != 'combined'
            or (plan is not None or c['object_unit'] == 'calculation_segment') and not (
                combined and plan and c['object_unit'] == 'calculation_segment'
                and c['target']['mode'] == 'all' and len(c['target']['sample_version_ids']) == 1
                and calculation.eligible(sources.get(c['target']['source_id'], {'data_types': []}))
                and not (c['columns'] or c.get('material_selection') or c.get('background_mode')
                         or c['background_source_ids'] or c['target']['exact_names']))):
        fail('workspace_calculation_confirmation_invalid', '请确认每个分段分别判断，并核对原始医嘱和计算规则。', 422)
    aspects = {x['id'] for x in a['C1']['aspects']}
    labels = {x['id'] for x in a['C10']['labels']}
    if c['target']['source_id'] is not None and (c['target']['source_id'] not in sources or not sources[c['target']['source_id']].get('target_supported', True)):
        fail('bridge_source_changed', '所选记录类别已经变化，请重新选择。')
    if c['target']['mode'] == 'author_scope':
        from app.services.authoring_target_scope import resolve
        resolved=resolve(checkpoint, capabilities, c['target'], target_suggestion)
        if c['target'].get('scope_receipt_refs') is not None and not resolved.get('target_class'):
            fail('bridge_target_receipt_unexpected','当前检查范围不使用类别样例，请重新查看。',422)
    if (not set(c['background_source_ids'] or []) <= {sid for sid,s in sources.items() if s.get('background_supported', True)}
            or not set(c['label_categories']) <= labels
            or any(not set(x['aspect_ids']) <= aspects or not x['purpose'].strip() for x in c['columns'] or [])):
        fail('bridge_confirmation_invalid', '检查方面或所选内容已经变化，请重新核对。', 422)
    scope = capabilities.get('narrative_scope') or {}
    target = sources.get(c['target']['source_id'], {})
    option_key = 'pdf_document_types' if target.get('source_kind') == 'pdf' else 'document_types'
    available = set(scope.get(option_key) or [])
    for column in c['columns'] or []:
        unavailable = [kind for kind in column.get('document_types', []) if kind not in available]
        if unavailable:
            named = '、'.join(unavailable)
            fail('bridge_column_document_types_unavailable', f'当前所选来源无法提供以下正文：{named}。请修改栏目使用的文书。',
                422, column_id=column['id'])
    needed = {(q['aspect_id'], q['file_id']) for q in propose(checkpoint, capabilities)['reference_questions']}
    roles = {(r['aspect_id'], r['file_id']) for r in c['reference_roles']}
    if not roles <= needed:
        fail('bridge_reference_role_invalid', '这份资料的用法不需要另行选择。', 422)
    if complete:
        target = c['target']
        if combined and not plan:
            fail('workspace_calculation_confirmation_required', '请先试算并确认计算规则。', 422)
        if combined:
            calculation.require_supported_background(checkpoint)
        if not target['source_id'] or not target['mode'] or c['object_unit'] != (
                'calculation_segment' if combined else 'source_row'):
            fail('bridge_target_required', '请选择检查哪些记录，并确认每条记录分别判断。', 422)
        if target['mode'] == 'exact_names' and (not target['exact_names'] or not target['sample_version_ids']):
            fail('bridge_names_required', '请勾选至少一个名称，或选择“这一类记录全部检查”。', 422)
        if target['mode'] == 'author_scope' and not target['sample_version_ids']:
            fail('bridge_preview_sample_required', '请先选择样例，查看这次会检查哪些记录。', 422)
        if c['background_source_ids'] is None or c['columns'] is None:
            fail('bridge_material_confirmation_required', '请核对参考记录和病程栏目；也可以明确选择不使用。', 422)
        if set(c['label_categories']) != labels:
            fail('bridge_labels_required', f'还有 {len(labels-set(c["label_categories"]))} 个结论词没归类。', 422)
        if roles != needed:
            fail('bridge_reference_role_required', '请说明所选资料在对应方面中怎样使用。', 422)
        if c['columns'] and not (capabilities.get('narrative_scope') or {}).get('document_types'):
            fail('bridge_narrative_scope_unavailable', '暂时无法确认哪些病程文字能用于整理。草稿已保留，请联系管理员处理。', 503)
        if not capabilities.get('packet_runtime'):
            fail('bridge_runtime_profile_unavailable', '暂时没有已核准的运行配置，草稿和选择已保留。', 503)
        if c.get('background_mode') == 'author_relevant' and c['background_source_ids'] and not capabilities['packet_runtime'].get('background_selection'):
            fail('background_selection_approval_required', '管理员尚未批准挑选背景记录的运行配置，草稿和选择已保留。', 503)
    return c


def compile_bridge(checkpoint, confirmation, capabilities, *, name, reference_scopes=None, material_items=None, target_suggestion=None):
    """Pure compiler. Runtime validation remains with the actual runtime owner."""
    c = validate_confirmation(checkpoint, confirmation, capabilities, complete=True, target_suggestion=target_suggestion)
    material_selection = c.get('material_selection')
    if material_selection is not None:
        if material_items is None:
            fail('bridge_material_confirmation_required', '请重新查看并确认材料准备建议。')
        if {i['id'] for i in material_items} != set(material_selection['selected_ids']):
            fail('bridge_material_confirmation_required', '材料准备建议与已选内容不一致，请重新查看。')
    else:
        material_items = None
    a = core_answers(checkpoint)
    aspects = a['C1']['aspects']
    ids = {x['id']: stable_id('check', x['id']) for x in aspects}
    all_ids = list(ids.values())
    sources = source_map(capabilities)
    target = sources[c['target']['source_id']]
    refs = {r['file_id']: r for r in checkpoint.get('reference_bindings', [])}
    if c.get('reference_scope') is not None and reference_scopes is None:
        fail('bridge_reference_scope_required', '请先查看并确认参考资料范围。')
    body = checkpoint['body_text']
    display = checkpoint.get('display')
    scoped = None
    if c['target']['mode'] == 'author_scope':
        from app.services.authoring_target_scope import declaration
        scoped = declaration(checkpoint, capabilities, c['target'], target_suggestion)
        body = scoped['prefix'] + body
    target_class = (scoped or {}).get('target_class')
    if target_class and (not material_items or sum(i.get('purpose')=='target' for i in material_items)!=1):
        fail('bridge_material_confirmation_required', '请先确认检查对象类别的资料和样例。')
    fixed_plan = c.get('calculation_plan')
    unit_text = ('每个合成分段分别判断，原始记录是这个分段的成员和出处。' if fixed_plan else
        '每条' + target['unit_label'] + '分别判断；同名多条记录分别检查。')
    body += '\n\n## 这一版的确认\n' + unit_text + '\n'
    rules = []

    def segment(title, text):
        nonlocal body
        body += '\n### ' + title + '\n'
        start = len(body)
        body += text + '\n'
        return dict(path=RULES_PATH, start=start, end=start+len(text), text_hash=hashlib.sha256(text.encode()).hexdigest())

    def rule(key, title, text, check_ids):
        if not check_ids:
            return
        loc = segment(title, text)
        rules.append(dict(rule_id=stable_id('rule', key), label=title, text=text, check_ids=check_ids, source_locator=loc))

    from app.services.authoring_light import TITLES
    core = {r['key']: r for r in checkpoint['core_rules']}
    for key in ('C2', 'C4', 'C5', 'C6', 'C7', 'C8', 'C10'):
        rule(key, TITLES[key], core[key]['adopted_text'], all_ids)
    # C9 is bound to its explicit aspect lists, never broadened to new aspects.
    from app.services.authoring_light import render_gap
    state = dict(core_answers=a)
    rule('C9.common', '信息不足的共同办法', render_gap(a['C9']['common'], state), [ids[x] for x in a['C9']['aspect_ids']])
    for d in a['C9']['diffs']:
        rule('C9.'+d['id'], d['gap'], render_gap(d['handling'], state), [ids[x] for x in d['aspect_ids']])
    # The checkpoint body already contains all effective advanced definitions. Keep
    # their confirmed scope in the text; never read mutable pending edits here.
    for s in checkpoint.get('supplements', []):
        rule('supplement.'+s['topic'], '已采用的补充', s['adopted_text'], all_ids)
    for i, advanced in enumerate(checkpoint.get('advanced_rules', [])):
        if advanced['kind'] == 'direct':
            receipt = advanced['confirmation']
            text = receipt.get('adopted_text') or receipt['answer'].get('text') or ''
            bindings = receipt.get('binding_snapshot') or []
        else:
            decision = advanced['decision']
            text = decision.get('answer', {}).get('text') or ''
            bindings = []
        if text.strip():
            bound_ids = [ids[b['id']] for b in bindings if b.get('id') in ids]
            rule('advanced.'+str(i), '已采用的进阶要求', text, bound_ids or all_ids)
    if scoped is not None:
        selection = deepcopy(scoped['selection'])
    else:
        selection_text = ('读取这类原始记录，由已确认的计算规则确定范围与分段。' if fixed_plan else
            '全部检查这类记录：'+target['label']+'；新出现的名称也检查。' if c['target']['mode']=='all'
            else '只检查已选择的精确名称：'+json.dumps(c['target']['exact_names'], ensure_ascii=False)+'；不自动扩展同义名称。')
        if target.get('source_kind') == 'pdf' and c['target']['mode'] == 'exact_names':
            selection_text += '尚未确认名称的原格保留检查，并说明范围尚不能确定。'
        loc = segment('检查对象', selection_text)
        selection = dict(data_types=deepcopy(target['data_types']), name_field=target['name_field'], source_locator=loc)
        if target.get('raw_projection'):
            selection['raw_projection'] = deepcopy(target['raw_projection'])
        if c['target']['mode'] == 'exact_names':
            selection.update(name_field=target['name_field'], exact_names=dict(values=c['target']['exact_names'], aliases={}, confirmed=True, source_locator=loc))
            if target.get('source_kind') == 'pdf':
                # These are literal cells confirmed against the selected samples,
                # not a vocabulary inferred from every cell in this PDF.
                selection['exact_names']['known_values'] = deepcopy(c['target']['exact_names'])
    source_rows = dict(selections=[selection])
    pdf_tables = []
    for sid in dict.fromkeys([c['target']['source_id'], *c['background_source_ids']]):
        source = sources[sid]
        if source.get('source_kind') == 'pdf':
            for mapping in source.get('pdf_tables') or []:
                if mapping not in pdf_tables:
                    pdf_tables.append(deepcopy(mapping))
            if not source.get('pdf_tables') and not source.get('raw_projection'):
                fail('bridge_source_unavailable', '这类表格的列含义尚未核准，草稿和选择已保留。', 503)
    if pdf_tables:
        from app.services.patient_record_pdf_source_rows import validate_mappings
        source_rows['pdf_tables'] = validate_mappings(pdf_tables)
    if target_class:
        from app.services.packet_fact_preparation import Classification, SourceRows
        source_rows = SourceRows.model_validate(source_rows).model_dump()
    background = []
    for sid in c['background_source_ids']:
        source = sources[sid]
        text = ('同一病历的'+source['label']+'作为候选背景，按你写的要求逐条挑选，拿不准的保留，不增加检查对象。'
            if c.get('background_mode') == 'author_relevant' else '同一病历的全部'+source['label']+'只作参考背景，不增加检查对象。')
        loc = segment('参考背景', text)
        background.append(dict(id=stable_id('background', sid), record_source='source_rows', data_types=deepcopy(source['data_types']),
            unresolved_policy='retain_as_unknown', member_identity_fields=['detail_id'], association_fields=['detail_id'], source_locator=loc))
        if c.get('background_mode') == 'author_relevant' and source.get('name_field'):
            background[-1]['name_field'] = source['name_field']
        if c.get('background_mode') == 'author_relevant':
            background[-1]['display_label'] = source['label']
    if fixed_plan:
        from app.services.authoring_workspace_calculation import source_scope
        background.append(source_scope(selection['data_types'], label='calculation-orders',
                                      locator=segment('计算所用原始记录', selection_text)))
        if any(slot['id'] == 'endpoints' for slot in fixed_plan['sources']):
            background.append(source_scope(['CASE_INFO'], label='calculation-endpoint',
                                          locator=segment('时间终点', '有原文可核对的出院日期。')))
    if not background:
        segment('参考背景', '不额外参考其他记录。')
    columns = []
    for column in c['columns']:
        scope = capabilities['narrative_scope']
        loc = segment(column['title'], column['purpose'])
        selector = dict(mode='all_hits', document_types=deepcopy(column.get('document_types', scope['document_types'])), keywords=[])
        if scope.get('source_data_types'):
            fail('bridge_narrative_scope_unavailable', '当前来源范围需要重新核准，草稿和选择已保留。', 503)
        columns.append(dict(id=column['id'], purpose=column['title']+'\n'+column['purpose'], preserve=deepcopy(PRESERVE),
            check_ids=[ids[x] for x in column['aspect_ids']], reading_scope='document_types', required=True,
            selector=dict(field_key=column['id'], scope='context', record_source=selector), source_locator=loc))
    if not columns:
        segment('病程整理', '本版不整理病程，只使用已选择的记录和依据资料。需要病程证据却没有取得时，按已确认的信息不足办法处理。')
    alias = {}
    for label in a['C10']['labels']:
        code = c['label_categories'][label['id']]
        if label['word'] in ('issue', 'no_concern', 'manual_required', 'not_applicable', 'out_of_scope') and label['word'] != code:
            fail('bridge_label_conflict', '这个结果词与系统类别有冲突，请在“结果用词”中分开写清楚。', 422)
        if label['word'] in alias:
            fail('bridge_label_conflict', '这个结果词有两种不同用法，请在“结果用词”中分开写清楚。', 422)
        alias[label['word']] = code
        segment('结果词归类', label['word']+'：'+label['meaning']+'；显示为'+CATEGORY_LABELS[code]+'。')
    if core['C10'].get('confirmed_by') != 'system':
        # A category can have several valid authored words. Only an
        # unambiguous choice becomes the shared label for counts and columns.
        authored = {code: words[0] for code in CATEGORY_LABELS
                    if len(words := [word for word, category in alias.items() if category == code]) == 1}
        if authored:
            display = display_for(dict(display=display))
            display['labels'] = {**authored, **(display.get('labels') or {})}
    checks, policies, combinations, lookups = [], {}, {}, {}
    for item in material_items or ():
        if item.get('definition_basis')=='author_definition':
            title = '已确认的类别定义，仅用于' + '、'.join(item['source_labels']) + '的' + '、'.join(item['aspect_labels'])
            rule('material.'+item['id'], title, item['definition'], [ids[a] for a in item['aspect_ids']])
    for aspect in aspects:
        aid, cid = aspect['id'], ids[aspect['id']]
        standard = next(s for s in a['C3']['standards'] if s['aspect_id']==aid)
        text = '\n'.join(x for x in (standard['method'], standard['note']) if x.strip())
        if not text:
            text = next(r['adopted_text'] for r in checkpoint['core_rules'] if r['key']=='C3')
        rule('C3.'+aid, aspect['label']+'的判断标准', text, [cid])
        references = []
        for fid in standard['file_ids']:
            ref = refs[fid]
            doc_id = ref.get('document_id') or ref.get('doc_id')
            if not doc_id:
                fail('bridge_reference_unavailable', '所选资料还没有可核对的来源身份，请重新查看。')
            selector = dict(doc_id=doc_id)
            if c.get('reference_scope') is not None:
                aspect_scopes = reference_scopes.get(aid,{}) if c['reference_scope'].get('by_aspect') is not None else reference_scopes
                if fid not in aspect_scopes:
                    fail('bridge_reference_scope_required', '每份使用的资料请至少选择一处内容。', 422)
                selector['confirmed_scope'] = deepcopy(aspect_scopes[fid])
            references.append(selector)
            role = 'standard' if standard['mode']=='reference' else next(r['role'] for r in c['reference_roles'] if r['aspect_id']==aid and r['file_id']==fid)
            rule('reference.'+aid+'.'+fid, aspect['label']+'的资料用法', '《'+ref['name']+'》'+('作为判断标准。' if role=='standard' else '作为补充说明。'), [cid])
        from app.services.authoring_light import uses_package
        if uses_package(standard):
            _declare_lookup(lookups, standard, cid, target, segment, aspect['label'])
        rids = [r['rule_id'] for r in rules if cid in r['check_ids']]
        checks.append(dict(check_id=cid, label=aspect['label'], instruction=aspect['label']+'\n'+text,
            source_quote=aspect['label'], assessed_basis_roles=['object_original','reference_original'],
            scope_basis_roles=['object_original'], input_scope=dict(complete_object=True),
            references=references, local_rule_ids=rids))
        topics = list(checkpoint['general_policy_binding']['unspecified_topics'])
        # A filled topic never proves every remaining local detail was specified.
        if checkpoint['general_policy_binding'].get('remaining_details'):
            topics.append('remaining_details')
        policies[cid] = dict(local_policy_state='partly_unspecified' if topics else 'defined', general_policy_topic_refs=topics,
            rule_refs=rids, reference_refs=[r['doc_id'] for r in references])
        applicable = list(dict.fromkeys(alias.values()))
        combinations[cid] = dict(applicable=applicable)
        # Exclusion is only an answer scope; no prose becomes a host predicate.
        if a['C5']['mode']=='partial' and aid not in a['C5']['aspect_ids'] or a['C6']['mode'] in ('exclude','background','conditional','partial'):
            combinations[cid]['excluded'] = ['not_applicable']
    prepared_materials = None
    if material_selection is not None:
        from app.services.authoring_material_preparation import compile_items
        prepared_materials = compile_items(material_items, source_sets={sid:stable_id('background',sid) for sid in c['background_source_ids']},
            check_ids=ids,segment=segment, target_binding=(dict(author_quote=target_class['author_quote'],
                source_rows_hash=digest(source_rows),source_ids=[target['id']],
                source_data_types={target['id']:deepcopy(target['data_types'])}) if target_class else None))
        if target_class:
            prepared_materials['classifications'] = [Classification.model_validate(value).model_dump()
                if value.get('purpose')=='target' else value for value in prepared_materials['classifications']]
    # Rules added for later aspects are per-aspect, so earlier bindings remain exact.
    key_body = dict(checkpoint=effective_checkpoint_hash(checkpoint), confirmation=effective_confirmation(c,checkpoint), compiler=VERSION, contract=CONTRACT,
        capabilities=capabilities_hash(capabilities))
    target_receipt_refs = c['target'].get('scope_receipt_refs') if target_class else None
    if target_class:
        from app.services.authoring_target_scope import UNKNOWN_SCOPE_NOTICE
        from app.services.packet_target_selection import SCHEMA as TARGET_SELECTION_SCHEMA
        key_body['target_selection_schema'] = TARGET_SELECTION_SCHEMA
        body += '\n' + UNKNOWN_SCOPE_NOTICE + '\n'
    if target_receipt_refs is not None:
        key_body['target_scope_receipts']=deepcopy(target_receipt_refs)
    key = digest(key_body)
    policy = dict(schema_version='judgement_policy/v1', policy_id='b1-'+key, policy_version='1',
        authoring_checkpoint_ref=dict(id=checkpoint['checkpoint_id'], hash=effective_checkpoint_hash(checkpoint),
            source_description_ref=dict(version=capabilities['version'],hash=capabilities_hash(capabilities)),
            general_policy_version=checkpoint['general_policy_binding']['version'],platform_policy_version=checkpoint['platform_policy_binding']['version']),
        platform_policy_ref='layered_evidence/v1', checks=policies)
    body += '\n仅使用已确认的结果词及含义；未完成和不适用单独交代，不计为正常。\n'
    if display is not None:
        from app.services.result_display import display_instruction
        body += display_instruction(display)
    candidate = dict(object_type='skill', display_name=name, description=checkpoint['body']['purpose'], resources=[dict(file_id=f,role='reference') for f in refs],
        environment_requirements=[], skill_spec=dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', system_prompt=body,
        input_schema=dict(fields=[dict(key='encounter', label='病历', type='encounter', required=True)]),
        output_schema=dict(fields=[], result_contract=dict(kind='patient_record_report', description='每条记录的每个方面分别判断；正常只计数，问题、需人工和未完成逐项列出。', required_keys=[],
            schema_version='check_items/v1', object_collection='record_source_rows', source_rows=source_rows, checks=checks,
            **({'display': deepcopy(display)} if display is not None else {}))),
        evidence_required=True, tool_runtime_tools=[], bundle_files=[dict(path=RULES_PATH, content=body)],
        material_plan=dict(schema_version='material_plan_v1', blocks=[dict(key='original',block='record.original_pages',version=1,params={})],
            ledger_mode='not_applicable', fact_preparation=dict(schema_version='fact_preparation/v1', value_sets={}, parameters={}, source_sets=background, columns=columns, calculations=[])),
        packet_execution=dict(mode=CONTRACT, packet_spec_version=2, group_by='record', page_unit='object_with_all_checks', evidence_policy='layered_evidence/v1'),
        packet_runtime=deepcopy(capabilities['packet_runtime']), answer_contract=dict(label_aliases=alias,allowed_combinations=combinations),
        judgement_policy=policy, shared_instructions=body, local_rules=rules))
    if fixed_plan:
        spec = candidate['skill_spec']
        spec['packet_execution']['object_unit'] = 'calculation_segment'
        spec['material_plan']['fact_preparation']['calculation_plan'] = deepcopy(fixed_plan)
        spec['output_schema']['result_contract']['description'] = unit_text + '正常只计数，问题、需人工和未完成逐项列出。'
    if lookups:
        if fixed_plan:
            fail('bridge_reference_lookup_unsupported', '按分段合并检查时暂不能按名称查数据包，请改用所选资料。', 422)
        candidate['skill_spec']['material_plan']['fact_preparation']['reference_lookups'] = list(lookups.values())
    if prepared_materials is not None:
        spec = candidate['skill_spec']
        preparation = spec['material_plan']['fact_preparation']
        if prepared_materials['classifications']:
            preparation['classifications'] = prepared_materials['classifications']
        if target_class:
            preparation['target_selection_schema'] = TARGET_SELECTION_SCHEMA
        spec['tool_runtime_tools'] = prepared_materials['tools']
    if lookups:
        from app.services.reference_lookup import required_tools
        spec = candidate['skill_spec']
        spec['tool_runtime_tools'] = list(dict.fromkeys([*spec['tool_runtime_tools'], *required_tools(lookups.values())]))
    if c.get('background_mode') is not None:
        candidate['skill_spec']['background_selection'] = dict(schema_version='background-selection/v1',mode=c['background_mode'],
            candidate_source_set_refs=[s['id'] for s in background],check_ids=all_ids,
            author_requirement=dict(facts=a['C4']['facts'],limit=a['C4']['limit'],overview=a['C4'].get('overview',''),
                source_locator=deepcopy(next(r['source_locator'] for r in rules if r['rule_id']==stable_id('rule','C4')))))
    return dict(candidate=candidate, generation_key=key, compiler_version=VERSION, checkpoint_hash=effective_checkpoint_hash(checkpoint), confirmation=c)


def load_capabilities(conn, *, user_id, is_admin):
    """Fail closed until the two existing owners provide approved server inputs.

    These are integration hooks, not a second source catalogue or model policy.
    See tasks/b2-bridge/INTERFACES.md; no client field can provide either input.
    """
    from app.services import patient_record_snapshots
    sources = getattr(patient_record_snapshots, 'authoring_bridge_sources', None)
    if sources is None:
        fail('bridge_source_descriptor_unavailable', '当前来源还没有可核准的逐条记录描述，草稿已保留。', 503)
    value = deepcopy(sources(conn, user_id=user_id, is_admin=is_admin))
    try:
        from app.services import packet_v2_contract
    except ImportError:
        fail('bridge_runtime_unavailable', '运行接口尚未接入，草稿和选择已保留。', 503)
    runtime = getattr(packet_v2_contract, 'authoring_bridge_runtime', None)
    value['packet_runtime'] = runtime(conn, user_id=user_id, is_admin=is_admin) if runtime else None
    return value


def current_checkpoint(conn, row, *, user_id, is_admin, expected_revision=None):
    from app.services import authoring_form_service as forms, authoring_light as light
    if (not forms.is_question_form(row) or not light.is_light(row['form_json']['authoring_questions'])):
        forms.reject_question_form(row)
        fail('bridge_light_required', '此入口只用于已完成的十题草稿。')
    if row['state'] == 'archived':
        fail('form_archived', '草稿已归档。')
    if expected_revision is not None and row['revision'] != expected_revision:
        fail('form_revision_conflict', '草稿已在其他页面修改，请重新查看。')
    projected = forms.question_project(conn, row, user_id=user_id, is_admin=is_admin)
    checkpoint = projected['authoring_checkpoint']
    saved_id = (_state(row).get('confirmation') or {}).get('checkpoint_id')
    saved = next((c for c in projected['authoring_checkpoints'] if c.get('valid') and c['checkpoint_id']==saved_id), None)
    if saved is not None:
        checkpoint = saved
    if not checkpoint or not checkpoint.get('valid') or not checkpoint.get('core_rules'):
        fail('bridge_checkpoint_required', '检查要求已修改。请先保存完整草稿，再生成新版本。')
    return checkpoint


def read_sample(conn, *, version_id, source, user_id, is_admin, names=None, selection=None):
    """Use the real ACL/artifact reader and the runtime owner's exact enumerator."""
    from app.services import patient_record_access as access
    from app.services.patient_record_run_context import load_user, authorized_version
    from app.services.patient_record_runtime_source import snapshot_material
    from app.services import patient_record_snapshots
    user = load_user(conn, user_id)
    selected = access.version(conn, version_id, user, lock=True, shared_lock=True)
    version, _ = authorized_version(conn, selected['encounter_id'], version_id, user, lock=True)
    kind = version.get('source_kind')
    if kind not in ('mda_medcase', 'pdf'):
        fail('bridge_source_unsupported', '这类材料还不能按你要求的单位逐条检查。草稿已保留。')
    if source.get('source_kind', 'mda_medcase') != kind:
        fail('bridge_source_mismatch', '样例与所选来源不一致，请选择对应的上传病历或院内导入材料。', 422)
    loc = dict(path='logic_notes', start=0, end=1, text_hash=hashlib.sha256(b'x').hexdigest())
    selection = deepcopy(selection) if selection is not None else dict(data_types=source['data_types'], name_field=source['name_field'], source_locator=loc)
    if source.get('raw_projection') and 'raw_projection' not in selection:
        selection['raw_projection'] = deepcopy(source['raw_projection'])
    if names is not None:
        selection['exact_names'] = dict(values=names, aliases={}, confirmed=True, source_locator=loc)
        if kind == 'pdf':
            selection['exact_names']['known_values'] = deepcopy(names)
    if kind == 'pdf':
        from app.services import patient_record_pdf_source_rows as pdf
        declaration = dict(selections=[selection])
        if source.get('pdf_tables'):
            declaration['pdf_tables'] = deepcopy(source['pdf_tables'])
        try:
            if not pdf.supported(declaration):
                raise ValueError('pdf_table_mapping_required')
            material = pdf.load_declared_material(conn, version, declaration)
            rows = pdf.enumerate_declared_source_rows(material, declaration)
        except ValueError as exc:
            fail('bridge_source_unavailable', '这份上传病历的内容尚不能完整读取，请核对材料后重试。',
                source_error=str(exc))
        if not rows['complete']:
            fail('bridge_source_incomplete', '这份上传病历的内容尚未完整读取，暂时不能确认检查范围。',
                coverage_gaps=deepcopy(rows['coverage_gaps']))
        if names is not None and not set(names) <= sample_names(rows, source):
            fail('bridge_name_not_in_sample', '只能选择当前有权查看的样例中实际出现的名称，请重新核对。', 422)
    else:
        snapshot, directory = snapshot_material(conn, version)
        if source.get('description_version'):
            try:
                patient_record_snapshots.validate_bridge_source_scope(snapshot, version)
            except ValueError:
                fail('bridge_source_scope_unverified', '这份材料包含尚未核准的来源类型或正文范围，草稿和选择已保留。', 409)
        enum = getattr(patient_record_snapshots, 'enumerate_source_rows', None)
        if enum is None:
            fail('bridge_runtime_unavailable', '逐条来源接口尚未接入，草稿已保留。', 503)
        rows = enum(snapshot, directory, dict(selections=[selection]))
    from app.services.patient_record_report_presentation import record_identity
    rows['sample']=dict(encounter_id=str(version['encounter_id']),version_id=str(version_id),label=record_identity(conn,version_id)['label'])
    return rows


def sample_metadata(conn, version_id, user_id):
    from app.services.patient_record_run_context import load_user
    from app.services.patient_record_access import version
    from app.services.patient_record_report_presentation import record_identity
    selected=version(conn,version_id,load_user(conn,user_id))
    return dict(encounter_id=str(selected['encounter_id']),version_id=str(version_id),label=record_identity(conn,version_id)['label'])


def sample_names(result, source):
    """Only literal, verified names from this source can establish provenance."""
    return {name for row in result.get('target_rows', result['all_rows']) if row['data_type'] in source['data_types']
        and row.get('verified') and isinstance(name := row['raw_fields'].get(source['name_field']), str) and name.strip()}


def scope_declaration(checkpoint, confirmation, capabilities, target_suggestion):
    if confirmation['target']['mode'] != 'author_scope':
        return None
    from app.services.authoring_target_scope import declaration
    return declaration(checkpoint, capabilities, confirmation['target'], target_suggestion)


def selection_receipt(result, source, declaration):
    decisions = [d for d in result['decisions'] if d['data_type'] in source['data_types']]
    counts = {state: sum(d['status'] == state for d in decisions) for state in ('included', 'excluded', 'unknown')}
    return dict(declaration_hash=declaration['declaration_hash'], candidate_count=len(decisions),
        **{k + '_count': v for k, v in counts.items()},
        decisions_hash=digest(sorted(decisions, key=lambda d: d['row_id'])))


def validate_samples(conn, confirmation, capabilities, *, user_id, is_admin, prior=None, observed=None,
        checkpoint=None, target_suggestion=None, state=None, resolved_inputs=None):
    target = confirmation['target']
    if not target['source_id'] or (target['mode']=='all' and not confirmation.get('calculation_plan')):
        return []
    source = source_map(capabilities)[target['source_id']]
    declaration = scope_declaration(checkpoint, confirmation, capabilities, target_suggestion)
    targeting = bool(declaration and declaration.get('target_class'))
    target_contract = None
    if targeting:
        if state is None:
            fail('bridge_preview_sample_required','请先查看类别范围样例，再保存这一版。',422)
        from app.services import authoring_target_scope_receipts as scope_owner
        if resolved_inputs is None:
            resolved_inputs = _resolve_confirmed_inputs(conn, checkpoint, capabilities, confirmation, state, user_id=user_id)
        references, materials = resolved_inputs
        target_contract = scope_owner.compiled_scope(checkpoint,capabilities,confirmation,target_suggestion,materials,references)
    receipts, names = [], set()
    for vid in target['sample_version_ids']:
        result = observed.get(vid) if observed is not None else None
        if result is None:
            result = read_sample(conn, version_id=vid, source=source, user_id=user_id, is_admin=is_admin,
                **({'selection': declaration['selection']} if declaration else {}))
            if observed is not None:
                observed[vid] = result
        receipts.append(dict(version_id=vid, identity=result['identity'], **({'sample':result['sample']} if result.get('sample') else {})))
        if declaration:
            receipts[-1]['selection'] = selection_receipt(result, source, declaration)
        if targeting:
            ref = (target.get('scope_receipt_refs') or {}).get(str(vid))
            value = (state.get('target_scope_receipts') or {}).get((ref or {}).get('scope_key'))
            if not value or any(value.get(k)!=ref.get(k) for k in ('scope_key','hash','receipt_hash')):
                fail('bridge_preview_sample_required','请先查看并确认这份类别范围样例。',422)
            try:
                scope_owner.validate(conn,value,result,*target_contract,user_id=user_id)
            except ValueError:
                fail('bridge_sample_changed','对象或资料已变化，请重新查看类别范围样例。')
            receipts[-1]['target_scope_receipt']=deepcopy(ref)
        names.update(sample_names(result, source))
    if target['mode']=='exact_names' and not set(target['exact_names']) <= names:
        fail('bridge_name_not_in_sample', '只能选择当前有权查看的样例中实际出现的名称，请重新核对。', 422)
    if prior is not None and prior != receipts:
        fail('bridge_sample_changed', '选用的样例已经变化，请重新查看后再生成。')
    return receipts


def _owned_context(conn, form_draft_id, *, user_id, is_admin, expected_revision=None, for_update=True):
    from app.services import authoring_form_service as forms
    row = forms._owned(conn, form_draft_id, user_id, for_update=for_update)
    checkpoint = current_checkpoint(conn, row, user_id=user_id, is_admin=is_admin, expected_revision=expected_revision)
    caps = load_capabilities(conn, user_id=user_id, is_admin=is_admin)
    return row, checkpoint, caps


def _state(row):
    return (row.get('generation_json') or {}).get('runtime_bridge') or dict(revision=0, receipts={})


def private_source_context(conn, form_draft_id, *, user_id, is_admin, expected_revision=None):
    from app.services import authoring_form_service as forms
    from app.services.authoring_workspace_adapters import ADAPTERS
    from app.services.authoring_workspace_service import workspace_of

    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    identity = (row.get('assist_json') or {}).get('workspace_source') or {}
    root = forms._owned(conn, identity.get('root_id'), user_id)
    ws = workspace_of(root) or {}
    adapter = ADAPTERS.get(ws.get('adapter_key'))
    attempt = ws.get('attempts', {}).get(identity.get('request_key')) or {}
    checkpoint = (row.get('generation_json') or {}).get('workspace_checkpoint')
    original = (row['form_json'].get('authoring_entry') or {}).get('original_text')
    if (not adapter or getattr(adapter, 'SOURCE_OWNER', None) != VERSION or root['state'] == 'archived'
            or row['state'] == 'archived' or attempt.get('cancelled')
            or forms.is_question_form(row) or attempt.get('source_draft_id') != form_draft_id
            or expected_revision not in (None, row['revision'])
            or not checkpoint or checkpoint.get('original_digest') != digest(original)
            or attempt.get('source_context_hash') != digest([checkpoint, _state(row)])):
        fail('workspace_source_changed', '试跑所用的说明或选材已变化，请重新核对。')
    return row, checkpoint, load_capabilities(conn, user_id=user_id, is_admin=is_admin)


def _change_target_source(state, source_id):
    """A source preference never carries consent or evidence from another scope."""
    state['target_source_preference'] = source_id
    for key in ('target_suggestion', 'confirmation_hash', 'last_author_scope_samples',
            'target_scope_receipts', 'material_suggestion', 'material_suggestion_context'):
        state.pop(key, None)
    state['samples'] = []
    if state.get('confirmation'):
        confirmation = deepcopy(state['confirmation'])
        confirmation['target'] = dict(source_id=source_id, mode=None, exact_names=[], sample_version_ids=[])
        confirmation.pop('material_selection', None)
        state['confirmation'] = confirmation


def project_bridge(row, checkpoint=None, *, conn=None, user_id=None, is_admin=False):
    """Projection carries choices and anchors, never cached patient source rows."""
    state = _state(row)
    history = []
    current = None
    for g in (row.get('generation_json') or {}).get('generations', []):
        if g.get('bridge_version') != VERSION:
            continue
        entry = {k:deepcopy(g.get(k)) for k in ('generation_key','source_revision','checkpoint_id','checkpoint_hash','apply_result','prepared_hash','failed')}
        if conn is not None and g.get('started') and not entry['apply_result']:
            from app.services.authoring_form_compile_service import _result
            entry['apply_result'] = _result(conn, g, user_id=user_id, is_admin=is_admin)
        entry.update(created_at=g.get('created_at'),version_number=None,confirmation=deepcopy(g.get('confirmation')),
            preview_run_id=g.get('preview_run_id'),preview_run_ids=[])
        confirmation=g.get('confirmation') or {}
        description={s['id']:s for s in (g.get('source_description') or {}).get('sources',[])}
        target=confirmation.get('target') or {}
        entry['summary']=dict(target_label=description.get(target.get('source_id'),{}).get('label'),mode=target.get('mode'),
            exact_names=deepcopy(target.get('exact_names',[])) if target.get('mode')=='exact_names' else [],
            background_labels=[description.get(sid,{}).get('label') for sid in confirmation.get('background_source_ids') or []],
            columns=deepcopy(confirmation.get('columns') or []),
            labels=deepcopy(((g.get('candidate') or {}).get('skill_spec') or {}).get('answer_contract',{}).get('label_aliases',{})))
        if confirmation.get('material_selection') is not None:
            from app.services.authoring_material_preparation import public
            saved=g.get('material_suggestion')
            if saved:
                entry['summary']['material_items']=[i for i in public(saved,dict(catalog_hash=saved['catalog_hash']))['items']
                    if i['id'] in confirmation['material_selection']['selected_ids']]
        if confirmation.get('background_mode') is not None:
            entry['summary']['background_mode'] = confirmation['background_mode']
        if g.get('target_suggestion'):
            entry['summary']['target_description'] = g['target_suggestion']['description']
        if confirmation.get('reference_scope') is not None:
            selectors = [r for check in ((g.get('candidate') or {}).get('skill_spec') or {}).get('output_schema', {}).get('result_contract', {}).get('checks', []) for r in check.get('references') or []]
            scopes = {r['confirmed_scope']['scope_hash']:r['confirmed_scope'] for r in selectors if r.get('confirmed_scope')}
            clauses = {(scope['identity']['exact']['doc_id'],tuple(clause['chunk_ids'])):
                dict(document_name=scope['title'],title=clause['title'],pages=deepcopy(clause['pages']))
                for scope in scopes.values() for clause in scope.get('clauses') or []}
            entry['summary']['reference_clauses'] = list(clauses.values())
        if entry['apply_result'] and conn is not None:
            entry['apply_result']=trial_result(entry['apply_result'],conn=conn)
            entry.update(version_number=entry['apply_result'].get('version_number'),created_at=entry['apply_result'].get('created_at'))
            from app.core.database import fetch_all
            from app.services.patient_record_run_access import bound_run_read_access
            runs=fetch_all(conn,"""SELECT run_id FROM general_runs WHERE user_id=%s AND skill_id=%s
                AND skill_version_id=%s AND run_purpose='studio_eval' ORDER BY created_at,run_id""",
                (user_id,entry['apply_result']['skill_id'],entry['apply_result']['version_id']))
            entry['preview_run_ids']=[r['run_id'] for r in runs if not bound_run_read_access(conn,r['run_id'],user_id)[1]]
            entry['preview_run_id']=entry['preview_run_ids'][-1] if entry['preview_run_ids'] else None
        entry['current'] = bool(checkpoint and effective_checkpoint_hash(checkpoint)==g['checkpoint_hash']
            and state.get('confirmation_hash')==g.get('confirmation_hash'))
        history.append(entry)
        if entry['current']:
            current = entry
    return dict(bridge_revision=state['revision'], confirmation=deepcopy(state.get('confirmation')),
        checkpoint_id=checkpoint['checkpoint_id'] if checkpoint else None,
        confirmation_current=bool(checkpoint and state.get('checkpoint_hash')==effective_checkpoint_hash(checkpoint)),
        generation=current, generations=history)


def get_bridge(conn, *, form_draft_id, user_id, is_admin=False, source_id=None, context=None):
    row, checkpoint, caps = (context.load if context else _owned_context)(conn, form_draft_id, user_id=user_id, is_admin=is_admin, for_update=False)
    state = _state(row)
    preference = source_id if source_id is not None else state.get('target_source_preference')
    selected=preference or (state.get('confirmation') or {}).get('target', {}).get('source_id')
    if selected not in {s['id'] for s in source_map(caps).values() if s.get('target_supported',True)}:
        selected=None
    state = _state(row)
    previous = state.get('confirmation') or {}
    required = previous.get('background_source_ids') or []
    if not set(required) <= set(source_map(caps)):
        fail('bridge_source_changed', '已确认的参考记录类别已经变化，请重新核对。')
    result = propose(checkpoint, caps, source_id=selected, required_source_ids=required)
    from app.services import authoring_target_scope as target_owner
    target_proposal = target_owner.current(state.get('target_suggestion'), checkpoint, caps)
    if target_proposal and preference is not None and target_proposal['source_id'] != preference:
        if target_proposal['status'] != 'unsupported' or state.get('target_source_preference') != preference:
            target_proposal = None
    if target_proposal:
        result['target_scope_proposal'] = target_owner.public(target_proposal)
        if target_proposal['status'] == 'suggested':
            result['confirmation']['target'].update(source_id=target_proposal['source_id'], mode='author_scope',
                scope_proposal_hash=target_proposal['proposal_hash'])
            if (result['confirmation']['background_source_ids'] is None
                    and source_map(caps)[target_proposal['source_id']].get('background_supported', True)):
                result['confirmation']['background_source_ids'] = [target_proposal['source_id']]
    from app.services import authoring_reference_scope as reference_owner
    proposal = None
    if checkpoint.get('reference_bindings'):
        try:
            proposal = _reference_reader(conn, checkpoint, user_id, state.get('reference_suggestion'))()
        except ValueError:
            result['reference_scope_unavailable'] = True
        if proposal is not None:
            result['reference_scope_proposal'] = reference_owner.public(proposal)
            if proposal.get('status') == 'suggested':
                result['confirmation']['reference_scope'] = reference_owner.default_choices(proposal)
    from app.services import authoring_material_preparation as material_owner
    classification_sources = material_owner.capability_catalog(caps)['sources']
    result['target_manual_options'] = [
        dict(source, classification_supported=bool(classification_sources.get(source['id'], {}).get('source_lookup')))
        for source in target_owner.vocabulary(caps)
    ]
    if target_proposal and target_proposal.get('target_class'):
        result['target_scope_proposal']['target_class'] = deepcopy(target_proposal['target_class'])
    result['material_manual_segments'] = [
        {key: span[key] for key in ('key', 'text', 'aspect_ids')}
        for span in material_owner.author_segments(checkpoint)
    ]
    result['material_manual_source_ids'] = [
        sid for sid, source in classification_sources.items() if source.get('source_lookup')
    ]
    result['material_has_reference_bindings'] = bool(checkpoint.get('reference_bindings'))
    material_confirmation = previous if previous and state.get('checkpoint_hash')==effective_checkpoint_hash(checkpoint) else result['confirmation']
    try:
        material_catalog = material_owner.catalog(checkpoint,caps,material_confirmation,proposal,target_proposal=target_proposal,
            saved=state.get('material_suggestion'),origin=state.get('material_suggestion_context'),previous_confirmation=previous)
        result['material_proposal'] = material_owner.public(state.get('material_suggestion'),material_catalog)
    except ValueError:
        result['material_proposal'] = dict(status='outdated',proposal_hash=(state.get('material_suggestion') or {}).get('hash',digest({})),items=[],gaps=[])
    suggestions = deepcopy(result['confirmation'])
    state = _state(row)
    result.update(project_bridge(row, checkpoint, conn=conn, user_id=user_id, is_admin=is_admin), source_revision=row['revision'])
    result['samples']=[]
    target=(state.get('confirmation') or {}).get('target',{})
    result['selected_name_samples']={name:[] for name in target.get('exact_names',[])}
    observed={}
    if state.get('confirmation') and result['confirmation_current']:
        try:
            validate_confirmation(checkpoint,state['confirmation'],caps,target_suggestion=state.get('target_suggestion'))
            resolved_inputs = _resolve_confirmed_inputs(conn, checkpoint, caps, state['confirmation'], state,
                user_id=user_id, reference_proposal=proposal)
            validate_samples(conn,state['confirmation'],caps,user_id=user_id,is_admin=is_admin,prior=state.get('samples'),observed=observed,
                checkpoint=checkpoint,target_suggestion=state.get('target_suggestion'),state=state,resolved_inputs=resolved_inputs)
        except Exception as exc:
            from fastapi import HTTPException
            from app.services.authoring_form_service import AuthoringFormError
            if not isinstance(exc,(AuthoringFormError,HTTPException)):
                raise
            result.update(confirmation_current=False,samples=[],stale_reason=getattr(exc,'code','bridge_sample_unavailable'))
            result['generation']=None
    source=source_map(caps).get(target.get('source_id'))
    for vid in target.get('sample_version_ids',[]):
        from fastapi import HTTPException
        from app.services.authoring_form_service import AuthoringFormError
        try:
            rows=observed.get(vid)
            if rows is None and source and source.get('name_field'):
                declaration = scope_declaration(checkpoint, state['confirmation'], caps, state.get('target_suggestion'))
                rows=read_sample(conn,version_id=vid,source=source,user_id=user_id,is_admin=is_admin,
                    **({'selection':declaration['selection']} if declaration else {}))
            result['samples'].append(deepcopy(rows['sample']) if rows and rows.get('sample') else sample_metadata(conn,vid,user_id))
            if rows:
                names=sample_names(rows,source)
                for name, versions in result['selected_name_samples'].items():
                    if name in names:
                        versions.append(vid)
        except (AuthoringFormError,HTTPException):
            result['sample_unavailable']=True
    if not result['confirmation_current']:
        result['generation']=None
        for entry in result['generations']:
            entry['current']=False
    # A saved confirmation is distinct from suggestions; neither implies consent.
    result['suggestions'] = suggestions
    if 'target_source_preference' in state:
        result['target_source_preference'] = state['target_source_preference']
    return result


def save_bridge(conn, *, form_draft_id, payload, user_id, is_admin=False, context=None):
    from app.services import authoring_form_service as forms
    row, checkpoint, caps = (context.load if context else _owned_context)(conn, form_draft_id, user_id=user_id, is_admin=is_admin,
        expected_revision=payload['expected_revision'])
    state = deepcopy(_state(row))
    if payload['confirmation'].get('calculation_plan') and context is None:
        fail('workspace_calculation_confirmation_required', '请在创建助手中试算并保存计算选择。', 422)
    request_id, payload_hash = str(payload['request_id']), digest(payload)
    resolved_inputs = _resolve_confirmed_inputs(conn, checkpoint, caps, payload['confirmation'], state, user_id=user_id)
    previous = state['receipts'].get(request_id)
    if previous:
        validate_confirmation(checkpoint, payload['confirmation'], caps, target_suggestion=state.get('target_suggestion'))
        validate_samples(conn, payload['confirmation'], caps, user_id=user_id, is_admin=is_admin,
            checkpoint=checkpoint,target_suggestion=state.get('target_suggestion'),state=state,
            prior=state.get('samples') if payload['confirmation']['target']['mode']=='author_scope' else None,
            resolved_inputs=resolved_inputs)
        if previous['payload_hash'] != payload_hash:
            fail('bridge_request_conflict', '这次保存的内容与原请求不同，请重新查看。')
        return get_bridge(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin, context=context)
    if state['revision'] != payload['expected_bridge_revision']:
        fail('bridge_revision_conflict', '这些选择已在其他页面修改，请重新查看。')
    c = validate_confirmation(checkpoint, payload['confirmation'], caps, target_suggestion=state.get('target_suggestion'))
    if c['target']['mode'] not in (None, 'author_scope') and not c.get('calculation_plan'):
        fail('bridge_target_scope_required', '请先理解检查范围，再采用与你要求一致的范围。', 422)
    old_source = (state.get('confirmation') or {}).get('target', {}).get('source_id')
    source_changed = bool(state.get('confirmation')) and c['target']['mode'] is None and old_source != c['target']['source_id']
    if 'source_id' in payload:
        preference = payload['source_id']
        if (c['target']['mode'] is not None or c['target']['source_id'] != preference
                or c['target']['sample_version_ids'] or c.get('material_selection') is not None):
            fail('bridge_confirmation_invalid', '更换记录类别后，请重新理解范围并选择样例。', 422)
        source_changed = True
    if source_changed:
        _change_target_source(state, c['target']['source_id'])
    samples = validate_samples(conn, c, caps, user_id=user_id, is_admin=is_admin,
        checkpoint=checkpoint,target_suggestion=state.get('target_suggestion'),state=state,resolved_inputs=resolved_inputs)
    # An ordinary save cannot adopt changed source material. Retain anchors even
    # through incomplete saves and sample replacement, without reading removed
    # versions. A genuinely new version can be selected instead.
    anchor = deepcopy(state.get('last_author_scope_samples'))
    old_target = (state.get('confirmation') or {}).get('target', {})
    if anchor is None and old_target.get('mode') == 'author_scope':
        anchor = dict(source_id=old_target['source_id'], scope_proposal_hash=old_target['scope_proposal_hash'],
            samples=deepcopy(state.get('samples') or []))
    if c['target']['mode'] == 'author_scope':
        same_scope = anchor and all(anchor.get(k) == c['target'][k] for k in ('source_id', 'scope_proposal_hash'))
        frozen = {r['version_id']: r for r in anchor['samples']} if same_scope else {}
        for receipt in samples:
            prior = frozen.get(receipt['version_id'])
            if prior and any(prior.get(k) != receipt.get(k) for k in ('identity', 'selection')):
                fail('bridge_sample_changed', '选用的样例已经变化，请选择正确的新版本后重新查看范围。')
            frozen[receipt['version_id']] = deepcopy(prior or receipt)
        anchor = dict(source_id=c['target']['source_id'], scope_proposal_hash=c['target']['scope_proposal_hash'],
            samples=list(frozen.values()))
    if anchor is not None:
        state['last_author_scope_samples'] = anchor
    _preserve_legacy_material_origin(conn,checkpoint,caps,state,user_id=user_id)
    # All new access checks happen before accepting a duplicate or storing choices.
    state.update(revision=state['revision']+1, confirmation=c, confirmation_hash=digest(effective_confirmation(c,checkpoint)),
        checkpoint_hash=effective_checkpoint_hash(checkpoint), samples=samples, source_revision=row['revision'])
    state['receipts'][request_id] = dict(payload_hash=payload_hash, revision=state['revision'])
    _persist_material_state(conn, row, state, form_draft_id=form_draft_id,
                            user_id=user_id, context=context, compare=False)
    return get_bridge(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin, context=context)


def suggest_bridge_targets(conn, *, form_draft_id, payload, user_id, is_admin=False, llm_client=None, context=None):
    """Seal an assistant suggestion or an explicitly entered author scope."""
    from app.services import authoring_target_scope as owner
    row, checkpoint, caps = (context.load if context else _owned_context)(conn, form_draft_id, user_id=user_id, is_admin=is_admin,
        expected_revision=payload['expected_revision'])
    state = deepcopy(_state(row))
    manual = payload.get('manual_scope')
    source_id = payload.get('source_id')
    payload = {key: value for key, value in payload.items()
        if value is not None or key not in ('source_id', 'manual_scope')}
    request_id = str(payload['request_id'])
    request_hash = digest(dict(action='target_suggestion', payload=payload, binding=owner.binding(checkpoint, caps)))
    prior = state.get('target_receipts', {}).get(request_id)
    prior_request_hash = prior['request_hash'] if isinstance(prior, dict) else prior
    if prior and prior_request_hash != request_hash:
        fail('bridge_request_conflict', '这次理解范围的内容与原请求不同，请重新查看。')
    current = owner.current(state.get('target_suggestion'), checkpoint, caps)
    if isinstance(prior, dict):
        if not current or current['proposal_hash'] != prior['result_hash']:
            fail('bridge_target_scope_changed', '检查范围已在其他操作中更新，请重新查看。')
        return get_bridge(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin, context=context)
    if source_id is not None and source_id not in {s['id'] for s in owner.vocabulary(caps)}:
        fail('bridge_source_changed', '请先选择当前支持的记录类别。', 422)
    if manual is not None and source_id is not None and manual['source_id'] != source_id:
        fail('bridge_manual_target_invalid', '请选择同一种记录类别，并核对检查范围原话。', 422)
    matches = current and (source_id is None or current['source_id'] == source_id)
    replay_unsupported = (current and prior and current['status'] == 'unsupported'
        and state.get('target_source_preference') == source_id)
    if manual is None and (matches or replay_unsupported):
        if source_id is not None and not prior:
            state.setdefault('target_receipts', {})[request_id] = request_hash
            _persist_material_state(conn, row, state, form_draft_id=form_draft_id,
                                    user_id=user_id, context=context, compare=False)
        return get_bridge(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin, context=context)
    if state['revision'] != payload['expected_bridge_revision']:
        fail('bridge_revision_conflict', '这些选择已在其他页面修改，请重新查看。')
    if manual is not None:
        try:
            suggestion = owner.proposal(checkpoint, caps, dict(manual, status='suggested',
                nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None))
        except ValueError:
            fail('bridge_manual_target_invalid', '请选择已有记录类别和条件，并引用检查范围中的原话。', 422)
        source_id = suggestion['source_id']
        confirmed_source = ((state.get('confirmation') or {}).get('target') or {}).get('source_id')
        existing_sources = {state.get('target_source_preference'), confirmed_source, (current or {}).get('source_id')}
        if existing_sources - {None, source_id}:
            _change_target_source(state, source_id)
        else:
            state['target_source_preference'] = source_id
    else:
        try:
            suggestion = owner.make_suggestion(conn, checkpoint, caps, user_id=user_id, llm_client=llm_client,
                **({'source_id':source_id} if source_id is not None else {}))
        except ValueError:
            fail('bridge_target_suggestion_failed', '助手这次没能给出建议，请手动选择检查范围。', 422)
        if source_id is not None and source_id != state.get('target_source_preference'):
            _change_target_source(state, source_id)
    state.update(revision=state['revision'] + 1, target_suggestion=suggestion)
    state.setdefault('target_receipts', {})[request_id] = (
        dict(request_hash=request_hash, result_hash=suggestion['proposal_hash']) if manual is not None else request_hash
    )
    _persist_material_state(conn, row, state, form_draft_id=form_draft_id,
                            user_id=user_id, context=context, compare=False)
    return get_bridge(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin, context=context)


def suggest_bridge_references(conn, *, form_draft_id, payload, user_id, is_admin=False, llm_client=None, context=None):
    """One explicit creation action. A saved exact result is reused on retry."""
    from app.services import authoring_reference_scope as owner
    row,checkpoint,caps=(context.load if context else _owned_context)(conn,form_draft_id,user_id=user_id,is_admin=is_admin,
        expected_revision=payload['expected_revision'])
    state=deepcopy(_state(row))
    try:
        proposal=owner.propose(conn,checkpoint,user_id=user_id)
        existing=owner.with_suggestion(proposal,state.get('reference_suggestion'))
    except ValueError:
        fail('bridge_reference_scope_changed','参考资料已更新，请重新查看原文后再建议。')
    if proposal is None:fail('bridge_reference_unavailable','请先选择用于判断的参考资料。',422)
    if existing.get('status')=='suggested':
        return get_bridge(conn,form_draft_id=form_draft_id,user_id=user_id,is_admin=is_admin,context=context)
    if state['revision']!=payload['expected_bridge_revision']:
        fail('bridge_revision_conflict','这些选择已在其他页面修改，请重新查看。')
    if not caps.get('packet_runtime'):
        fail('bridge_runtime_profile_unavailable','暂时没有已核准的运行配置，草稿和选择已保留。',503)
    try:
        result=owner.make_suggestions(conn,checkpoint,proposal,caps['packet_runtime'],user_id=user_id,llm_client=llm_client)
    except Exception:
        fail('bridge_reference_suggestion_failed','这次没能完成参考范围建议，草稿和选择已保留。可以稍后重试。',502)
    try:
        fresh=owner.propose(conn,checkpoint,user_id=user_id)
    except ValueError:
        fail('bridge_reference_scope_changed','参考资料已更新，请重新查看原文后再建议。')
    if fresh is None or fresh['catalog_hash']!=proposal['catalog_hash']:
        fail('bridge_reference_scope_changed','参考资料已更新，请重新查看原文后再建议。')
    state.update(reference_suggestion=result,revision=state['revision']+1,
        reference_suggestion_request_id=str(payload['request_id']))
    _persist_material_state(conn, row, state, form_draft_id=form_draft_id,
                            user_id=user_id, context=context, compare=False)
    return get_bridge(conn,form_draft_id=form_draft_id,user_id=user_id,is_admin=is_admin,context=context)


def _reference_reader(conn, checkpoint, user_id, suggestion):
    from app.services import authoring_reference_scope as owner

    @cache
    def read():
        return owner.with_suggestion(owner.propose(conn, checkpoint, user_id=user_id), suggestion)

    return read


def _resolve_reference_scope(conn, checkpoint, confirmation, *, user_id, proposal=None, suggestion=None, complete=False,
        read_references=None):
    choices = confirmation.get('reference_scope')
    if choices is None:
        return None
    from app.services import authoring_reference_scope as owner
    try:
        if proposal is None:
            proposal = (read_references or _reference_reader(conn, checkpoint, user_id, suggestion))()
        if proposal is None:
            raise ValueError('reference_scope_reconfirmation_required')
        if choices.get('by_aspect') is not None:
            aspects = core_answers(checkpoint)['C1']['aspects']
            standards = core_answers(checkpoint)['C3']['standards']
            if set(choices['by_aspect']) != {a['id'] for a in aspects}:
                raise ValueError('reference_scope_reconfirmation_required')
            if set(choices['selected_ids']) != {i for ids in choices['by_aspect'].values() for i in ids}:
                raise ValueError('reference_scope_reconfirmation_required')
            result={}
            entries={e['id']:e for e in proposal['entries']}
            for a in aspects:
                files=next(s['file_ids'] for s in standards if s['aspect_id']==a['id'])
                if any(i not in entries or entries[i]['file_id'] not in files for i in choices['by_aspect'][a['id']]):
                    raise ValueError('reference_scope_reconfirmation_required')
                result[a['id']]=owner.resolve_choices(proposal,choices,required_files=files if complete else [],aspect_id=a['id'])
            return result
        required = {fid for s in core_answers(checkpoint)['C3']['standards'] for fid in s['file_ids']}
        return owner.resolve_choices(proposal, choices, required_files=required if complete else [])
    except ValueError as exc:
        if str(exc) == 'reference_scope_selection_required':
            fail('bridge_reference_scope_required', '每份使用的资料请至少选择一处内容。', 422)
        fail('bridge_reference_scope_changed', '参考资料或判断方法已更新，请查看原文后重新确认参考范围。')


def _material_catalog(conn, checkpoint, caps, confirmation, state, *, user_id, reference_proposal=None, read_references=None):
    from app.services import authoring_material_preparation as owner
    if reference_proposal is None and confirmation.get('reference_scope') is not None:
        reference_proposal=(read_references or _reference_reader(conn, checkpoint, user_id, state.get('reference_suggestion')))()
    return owner.catalog(checkpoint,caps,confirmation,reference_proposal,target_proposal=state.get('target_suggestion'),
        saved=state.get('material_suggestion'),origin=state.get('material_suggestion_context'),
        previous_confirmation=state.get('confirmation'))


def _preserve_legacy_material_origin(conn, checkpoint, caps, state, *, user_id):
    from app.services import authoring_material_preparation as owner
    saved, previous = state.get('material_suggestion'), state.get('confirmation')
    if not saved or not previous or state.get('material_suggestion_context'):
        return
    try:
        catalogue = _material_catalog(conn,checkpoint,caps,previous,state,user_id=user_id)
        if catalogue['catalog_hash'] == saved.get('catalog_hash'):
            owner.public(saved,catalogue)
            state['material_suggestion_context'] = owner.catalog_origin(saved,previous)
    except ValueError:
        # A stale proposal can never lend its former context to a new save.
        return


def _resolve_materials(conn, checkpoint, caps, confirmation, state, *, user_id, reference_proposal=None, read_references=None):
    selection=confirmation.get('material_selection')
    if selection is None:
        return None
    from app.services import authoring_material_preparation as owner
    try:
        current=_material_catalog(conn,checkpoint,caps,confirmation,state,user_id=user_id,
            reference_proposal=reference_proposal,read_references=read_references)
        return owner.resolve(state.get('material_suggestion'),current,selection)
    except ValueError:
        fail('bridge_material_suggestion_changed','作者要求、依据范围或来源能力已变化，请重新整理并确认。')


def _resolve_confirmed_inputs(conn, checkpoint, caps, confirmation, state, *, user_id,
        reference_proposal=None, complete=False):
    read_references = _reference_reader(conn, checkpoint, user_id, state.get('reference_suggestion'))
    references = _resolve_reference_scope(conn, checkpoint, confirmation, user_id=user_id,
        proposal=reference_proposal, read_references=read_references, complete=complete)
    materials = _resolve_materials(conn, checkpoint, caps, confirmation, state, user_id=user_id,
        reference_proposal=reference_proposal, read_references=read_references)
    return references, materials


def _persist_material_state(conn, row, state, *, form_draft_id, user_id, context=None, compare=True):
    from app.core.database import fetch_one
    from psycopg.types.json import Jsonb
    data=deepcopy(row.get('generation_json') or {});data['runtime_bridge']=state
    if len(json.dumps(data,ensure_ascii=False).encode())>16*1024*1024:
        fail('bridge_capacity_exceeded','这份草稿的整理内容过大，原草稿已保留。',422)
    if context:
        context.save(data)
        return
    if not compare:
        fetch_one(conn, '''UPDATE authoring_form_drafts SET generation_json=%s,updated_at=now()
            WHERE form_draft_id=%s AND owner_user_id=%s RETURNING form_draft_id''',
            (Jsonb(data), form_draft_id, user_id))
        return
    updated=fetch_one(conn,"""UPDATE authoring_form_drafts SET generation_json=%s,updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s
        AND generation_json IS NOT DISTINCT FROM %s RETURNING form_draft_id""",
        (Jsonb(data),form_draft_id,user_id,row['revision'],Jsonb(row.get('generation_json') or {})))
    if not updated:
        fail('bridge_revision_conflict','草稿已在其他页面修改，请重新查看。')


def suggest_bridge_materials(conn, *, form_draft_id, payload, user_id, is_admin=False, llm_client=None, context=None):
    """The only material-authoring action allowed to invoke a model."""
    from app.services import authoring_material_preparation as owner
    row,checkpoint,caps=(context.load if context else _owned_context)(conn,form_draft_id,user_id=user_id,is_admin=is_admin,
        expected_revision=payload['expected_revision'])
    state=deepcopy(_state(row))
    c=validate_confirmation(checkpoint,payload['confirmation'],caps,target_suggestion=state.get('target_suggestion'))
    _resolve_reference_scope(conn,checkpoint,c,user_id=user_id,suggestion=state.get('reference_suggestion'))
    manual=payload.get('manual_item')
    if manual is None:
        payload={key:value for key,value in payload.items() if key!='manual_item'}
    request_id=str(payload['request_id']); payload_hash=digest(payload)
    current=_material_catalog(conn,checkpoint,caps,c,state,user_id=user_id)
    previous=state.get('material_requests',{}).get(request_id)
    if previous and previous['payload_hash']!=payload_hash:
        fail('bridge_request_conflict','这次整理的内容与原请求不同，请重新查看。')
    projected=owner.public(state.get('material_suggestion'),current)
    existing=state.get('material_suggestion') if projected['status']=='suggested' else None
    add_drug_label_target = manual is None and owner.needs_drug_label_target(current, (existing or {}).get('items', []))
    if previous or (manual is None and existing and not add_drug_label_target):
        if projected['status']!='suggested':
            fail('bridge_material_suggestion_changed','要求或材料已变化，请重新整理。')
        if previous and manual is not None and previous['result_hash']!=projected['proposal_hash']:
            fail('bridge_material_suggestion_changed','类别已在其他操作中更新，请重新查看。')
        if not previous:
            state.setdefault('material_requests',{})[request_id]=dict(payload_hash=payload_hash,result_hash=state['material_suggestion']['hash'])
            _persist_material_state(conn,row,state,form_draft_id=form_draft_id,user_id=user_id,context=context)
        response=get_bridge(conn,form_draft_id=form_draft_id,user_id=user_id,is_admin=is_admin,context=context)
        response['material_proposal']=projected
        return response
    if state['revision']!=payload['expected_bridge_revision']:
        fail('bridge_revision_conflict','这些选择已在其他页面修改，请重新查看。')
    if manual is not None:
        issues=[]
        validated=owner.validate_output(current,dict(items=[manual],gaps=[]),issues=issues,manual=True)
        if issues or len(validated['items'])!=1:
            fail('bridge_manual_material_invalid','请核对类别原话、检查方面、记录和资料出处。',422,issues=issues)
        item=validated['items'][0]
        items=[value for value in (existing or {}).get('items',[]) if value['id']!=item['id']
            and not (item.get('purpose')=='target' and value.get('purpose')=='target')]
        result=dict(schema_version=owner.ALGORITHM,catalog_hash=current['catalog_hash'],
            items=[*items,item],gaps=deepcopy((existing or {}).get('gaps',[])),model_calls=0)
        result['hash']=digest(result)
    else:
        if not caps.get('packet_runtime'):
            fail('bridge_runtime_profile_unavailable','暂时没有已核准的运行配置，草稿和选择已保留。',503)
        try:
            if add_drug_label_target:
                result=owner.suggest_drug_label_target(current,existing)
            else:
                result=owner.make_suggestions(conn,current,caps['packet_runtime'],user_id=user_id,llm_client=llm_client)
        except owner.MaterialSuggestionInvalid as exc:
            fail('bridge_material_suggestion_failed','助手这次没能给出建议，请核对后手动填写。',502,
                issues=exc.issues,model_calls_used=exc.model_calls_used)
        except Exception:
            fail('bridge_material_suggestion_failed','助手这次没能给出建议，请按需手动填写。',502)
    fresh=_material_catalog(conn,checkpoint,caps,c,state,user_id=user_id)
    if fresh['catalog_hash']!=current['catalog_hash']:
        fail('bridge_material_suggestion_changed','材料已变化，请重新查看后整理。')
    state.update(material_suggestion=result,material_suggestion_context=owner.catalog_origin(result,c),
        revision=state['revision']+1)
    state.setdefault('material_requests',{})[request_id]=dict(payload_hash=payload_hash,result_hash=result['hash'])
    # FOR UPDATE plus revision/content CAS prevents a separate writer from replacing the result.
    _persist_material_state(conn,row,state,form_draft_id=form_draft_id,user_id=user_id,context=context)
    response=get_bridge(conn,form_draft_id=form_draft_id,user_id=user_id,is_admin=is_admin,context=context)
    response['material_proposal']=owner.public(result,fresh)
    return response


def candidates(conn, *, form_draft_id, source_id, version_id, user_id, is_admin=False, search='', page=1, page_size=50, context=None):
    row, _, caps = (context.load if context else _owned_context)(conn, form_draft_id, user_id=user_id, is_admin=is_admin)
    source = source_map(caps).get(source_id)
    if source is None:
        fail('bridge_source_changed', '请先选择当前支持的记录类别。', 422)
    rows = read_sample(conn, version_id=version_id, source=source, user_id=user_id, is_admin=is_admin)
    values, unknown = {}, 0
    for r in rows.get('target_rows', rows['all_rows']):
        if r['data_type'] not in source['data_types']:
            continue
        name = r['raw_fields'].get(source['name_field'])
        if not r.get('verified') or not isinstance(name,str) or not name.strip():
            unknown += 1
        else:
            values[name] = values.get(name,0)+1
    items = [dict(name=n, count=count) for n,count in sorted(values.items()) if search in n]
    return dict(source_revision=row['revision'], source_id=source_id, version_id=version_id, identity=rows['identity'],
        sample=deepcopy(rows.get('sample')),
        items=items[(page-1)*page_size:page*page_size], total=len(items), page=page,page_size=page_size,unknown_rows=unknown)


def preview(conn, *, form_draft_id, payload, user_id, is_admin=False, llm_client=None, context=None):
    row, checkpoint, caps = (context.load if context else _owned_context)(conn, form_draft_id, user_id=user_id, is_admin=is_admin, expected_revision=payload['expected_revision'])
    state = _state(row)
    c = validate_confirmation(checkpoint, payload['confirmation'], caps, target_suggestion=state.get('target_suggestion'))
    reference_scopes = _resolve_reference_scope(conn,checkpoint,c,user_id=user_id,suggestion=state.get('reference_suggestion'))
    material_items = _resolve_materials(conn,checkpoint,caps,c,state,user_id=user_id)
    if not c['target']['source_id'] or not c['target']['mode']:
        fail('bridge_target_required', '请先选择检查哪些记录。', 422)
    if c['target']['mode']=='exact_names' and not c['target']['exact_names']:
        fail('bridge_names_required', '请勾选至少一个名称，或选择“这一类记录全部检查”。', 422)
    vid=payload.get('sample_version_id')
    if vid is None and len(c['target']['sample_version_ids']) == 1:
        vid=c['target']['sample_version_ids'][0]
    if vid is None:
        fail('bridge_preview_sample_required', '请选择一份样例查看本次会检查哪些记录。', 422)
    source = source_map(caps)[c['target']['source_id']]
    declaration = scope_declaration(checkpoint, c, caps, state.get('target_suggestion'))
    result=read_sample(conn,version_id=vid,source=source,user_id=user_id,is_admin=is_admin,
        names=c['target']['exact_names'] if c['target']['mode']=='exact_names' else None,
        **({'selection':declaration['selection']} if declaration else {}))
    target_scope_ref = None
    if declaration and declaration.get('target_class'):
        from app.services import authoring_target_scope_receipts as scope_owner
        prepared = scope_owner.prepare(conn,row,checkpoint,caps,c,state['target_suggestion'],material_items,reference_scopes,
            result,user_id=user_id,llm_client=llm_client)
        current = read_sample(conn,version_id=vid,source=source,user_id=user_id,is_admin=is_admin,selection=declaration['selection'])
        target_declaration,target_contract = scope_owner.compiled_scope(checkpoint,caps,c,state['target_suggestion'],material_items,reference_scopes)
        scope_owner.validate(conn,prepared,current,target_declaration,target_contract,user_id=user_id)
        state=deepcopy(state)
        values=state.setdefault('target_scope_receipts',{})
        existing=values.get(prepared['scope_key'])
        if existing is not None and existing!=prepared:
            fail('bridge_sample_changed','这份范围样例已变化，请重新查看。')
        values[prepared['scope_key']]=prepared
        state['revision']+=1
        _persist_material_state(conn,row,state,form_draft_id=form_draft_id,user_id=user_id,context=context)
        target_scope_ref=dict(version_id=str(vid),**{k:prepared[k] for k in ('scope_key','hash','receipt_hash')})
        decisions={d['object_id']:d for d in prepared['receipt']['decisions']}
        result=deepcopy(result)
        for decision in result['decisions']:
            if decision.get('object_id') in decisions:
                choice=decisions[decision['object_id']]
                decision.update(status=choice['state'],reason='target_class_'+choice['state'])
                if choice.get('basis_label'):
                    decision['basis_reason'] = choice['reason']
        result['objects']={oid:obj for oid,obj in result['objects'].items() if decisions[oid]['state']=='included'}
    else:
        validate_samples(conn,c,caps,user_id=user_id,is_admin=is_admin,observed={vid:result},
            checkpoint=checkpoint,target_suggestion=state.get('target_suggestion'))
    background_types={t for sid in c['background_source_ids'] or [] for t in source_map(caps)[sid]['data_types']}
    from app.services.packet_v2_required_sources import select
    object_snapshot = dict(objects=[dict(obj, object_id=oid) for oid,obj in result['objects'].items()])
    from app.services.record_source_raw_entries import parent_rows
    required = select(object_snapshot,
        {'confirmed-background':dict(members=[r for r in result['all_rows'] if r['data_type'] in background_types])},
        parent_rows=parent_rows(object_snapshot, result['all_rows']))
    targets={member['row_id'] for obj in result['objects'].values() for member in obj['members']}
    count=len(result['objects']); checks=len(core_answers(checkpoint)['C1']['aspects'])
    decisions=[d for d in result['decisions'] if d['data_type'] in source['data_types']]
    counts={s:sum(d['status']==s for d in decisions) for s in ('included','excluded','unknown')}
    rows={r['row_id']:r for r in [*result['all_rows'],*result.get('target_rows', [])]}
    selection_samples=[]
    reasons=dict(exact_selection='属于这次检查范围',exact_value_not_selected='来源字段明确属于范围外',
        source_field_unknown='范围所需字段缺失或出现新值，保留检查',source_name_missing='记录名称缺失，保留检查',
        source_fields_or_original_unverified='记录字段或原文暂不能核实，保留检查',
        target_class_included='资料出处核实属于作者声明的类别，纳入检查',
        target_class_excluded='资料出处核实不属于作者声明的类别，排除本次检查',
        target_class_unknown='类别尚不能确定，请人工确认检查范围',
        raw_entry_boundary_unknown='原始条目的边界尚不能确定，保留检查')
    for status in ('included','excluded','unknown'):
        for d in [d for d in decisions if d['status']==status and d['row_id'] in rows][:3]:
            r=rows[d['row_id']]
            selection_samples.append(dict(object_id=d['row_id'],name=r['raw_fields'].get(source['name_field']) or '未识别来源条目',
                status=status,reason=d.get('basis_reason') or reasons.get(d['reason'],'范围暂不能确定，保留检查'),
                fields=deepcopy(r['raw_fields']),sources=deepcopy(r['sources'])))
    response = dict(source_revision=row['revision'], identity=result['identity'], object_count=count, check_count=checks, item_count=count*checks,
        sample=deepcopy(result.get('sample')),objects=[dict(object_id=oid,name=obj['name'],sources=deepcopy(obj['sources']),issues=deepcopy(obj.get('issues',[])),
            background_count=len(set(required['by_object'][oid]['row_ids'])-{m['row_id'] for m in obj['members']})) for oid,obj in result['objects'].items()],
        background_count=len(set(required['rows'])-targets),
        candidate_count=len(decisions),included_count=counts['included'],excluded_count=counts['excluded'],
        unknown_count=counts['unknown'],selection_samples=selection_samples)
    if target_scope_ref is not None:
        response.update(scope_receipt_ref=target_scope_ref,bridge_revision=state['revision'])
        segments = prepared['receipt']['classification_result']['segments']
        if segments and all(segment['status'] != 'completed'
                or len(segment['repairable_cells']) == len(segment['cells']) for segment in segments):
            response['sample_suggestion_failed'] = True
    return response


def _validate_references(conn, row, checkpoint, *, user_id, is_admin):
    from app.services import authoring_light as light, general_authoring_service as owner
    exact_ids = [ref['file_id'] for ref in checkpoint.get('reference_bindings', [])]
    private = 'original_digest' in checkpoint
    if private and set(row['form_json']['basis_file_ids']) != set(exact_ids):
        fail('bridge_reference_changed', '所选资料必须逐项注明用途，或移除未使用的资料。')
    current = light.method_sources(conn, row, user_id=user_id, is_admin=is_admin, lock=True,
                                   method_ids=exact_ids if private else None)
    for ref in checkpoint.get('reference_bindings', []):
        live = current.get(ref['file_id'])
        if not live or any(live.get(k)!=ref.get(k) for k in ('file_id','document_id','version','file_hash','parse_run_id')):
            fail('bridge_reference_changed', '选用的资料已经变化或无权查看，请重新核对完整草稿。')
    try:
        resources = owner._resolve_resources(conn, resources=[dict(file_id=f['file_id'],role='reference') for f in checkpoint.get('reference_bindings', [])],
            user_id=user_id,is_admin=is_admin)
    except owner.ResourceBindingError:
        fail('bridge_reference_changed', '选用的资料已经变化或无权查看，请重新核对完整草稿。')
    # Index/readiness gaps remain visible and keep the runtime's existing
    # material-completeness gate. They do not invent a different creation gate.
    from app.services.skill_reference_scope_service import member, validate_members
    try:
        gaps = validate_members(conn, [member(conn, r['doc_id']) for r in resources], user_id=user_id, is_admin=is_admin)
        if private and gaps:
            fail('bridge_reference_changed', '所选资料还没准备好，请重新选材。')
    except ValueError:
        fail('bridge_reference_changed', '选用的资料内容已经变化，请重新核对完整草稿。')
    return resources


def _bridge_generation(row, key):
    return next((g for g in (row.get('generation_json') or {}).get('generations', []) if g.get('generation_key')==key and g.get('bridge_version')==VERSION),None)


def prepare_bridge(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, workspace_source=False):
    from app.services import authoring_form_service as forms, authoring_form_compile_service as compile_owner
    from app.services import general_authoring_session_service as sessions, general_authoring_service as apply_owner
    from app.schemas.authoring_form import AuthoringFormInput
    load = private_source_context if workspace_source else _owned_context
    row, checkpoint, caps = load(conn, form_draft_id, user_id=user_id,is_admin=is_admin,expected_revision=expected_revision)
    state = _state(row)
    if not state.get('confirmation') or state.get('checkpoint_hash')!=effective_checkpoint_hash(checkpoint):
        fail('bridge_confirmation_required', '请先保存这一版的选择，再生成。')
    c = validate_confirmation(checkpoint,state['confirmation'],caps,complete=True,target_suggestion=state.get('target_suggestion'))
    reference_scopes, material_items = _resolve_confirmed_inputs(conn, checkpoint, caps, c, state,
        user_id=user_id, complete=True)
    samples=validate_samples(conn,c,caps,user_id=user_id,is_admin=is_admin,prior=state.get('samples'),
        checkpoint=checkpoint,target_suggestion=state.get('target_suggestion'),state=state,
        resolved_inputs=(reference_scopes, material_items))
    resources=_validate_references(conn,row,checkpoint,user_id=user_id,is_admin=is_admin)
    compiled=compile_bridge(checkpoint,c,caps,name=row['form_json']['name'],reference_scopes=reference_scopes,material_items=material_items,
        target_suggestion=state.get('target_suggestion'))
    key=compiled['generation_key']
    generation=_bridge_generation(row,key)
    if generation and generation.get('started') and (not generation.get('failed')
            or compile_owner._result(conn,generation,user_id=user_id,is_admin=is_admin)):
        return {**compile_owner.project_generation(generation), 'source_revision':expected_revision, 'generation_key':key,
            'runtime_bridge':dict(checkpoint_id=checkpoint['checkpoint_id'],confirmation_hash=state['confirmation_hash'])}
    if c['target']['mode'] != 'author_scope' and not (workspace_source and c.get('calculation_plan')):
        fail('bridge_target_scope_required', '请先理解检查范围，再采用与你要求一致的范围。', 422)
    # At most one apply can be in flight for this draft; a changed confirmation
    # cannot escape the old generation's durable recovery anchor.
    prior=[g for g in (row.get('generation_json') or {}).get('generations',[]) if g.get('started') and g.get('generation_key')!=key]
    previous=prior[-1] if prior else None
    base=None
    if previous:
        result=compile_owner._result(conn,previous,user_id=user_id,is_admin=is_admin)
        if not result and not previous.get('failed'):
            fail('form_previous_generation_pending','上一版仍在保存，请先查看保存结果。')
        base={k:result[k] for k in ('skill_id','version_id')} if result else None
    workspace_base = (row.get('generation_json') or {}).get('workspace_base') if workspace_source else None
    if workspace_base:
        from app.services.skill_reference_scope_service import meta
        from app.core.database import fetch_one
        base = workspace_base['version']
        old_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
            (base['skill_id'], base['version_id']))
        source = meta(old_version or {}).get('form_source') or {}
        old_row, previous, _ = forms._resolve_saved_form_generation(
            conn, skill_id=base['skill_id'], version=old_version, source=source, user_id=user_id, is_admin=is_admin)
        if str(old_row['form_draft_id']) != workspace_base['source_draft_id']:
            fail('workspace_source_changed', '上一版的试跑来源已变化，请重新核对。')
    form=AuthoringFormInput.model_validate(row['form_json'])
    if form.assets or form.asset_operations:
        fail('bridge_assets_require_review','这一版使用已确认的依据资料；附件尚未核准为可分享内容，请先移除附件。',422)
    candidate=compiled['candidate']
    # The installed runtime is authoritative. B's baseline intentionally has no
    # v2 executor: report its absence, never bypass the owner validator.
    try:
        from app.services.packet_v2_contract import validate  # noqa: F401: require installed v2 owner
        from app.services.per_check_packet_contract import validate_packet_declaration
        spec=candidate['skill_spec']
        from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
        declared_tools=normalize_tool_runtime_tools(spec['tool_runtime_tools'],runtime_mode=spec['runtime_mode'],
            execution_protocol=spec['execution_protocol'],input_schema=spec['input_schema'])
        validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],execution_protocol=spec['execution_protocol'],
            input_schema=spec['input_schema'],output_schema=spec['output_schema'],logic_notes=spec['system_prompt'],bundle_files=spec['bundle_files'],
            tool_runtime_tools=declared_tools,
            skill_config=apply_owner._draft_skill_config(candidate),
            authoring_meta=dict(evidence_required=True)))
        blocking=sessions.validate_skill_candidate(candidate,inherited_bundle=True,canonicalize=True)
    except ImportError:
        fail('bridge_runtime_unavailable','运行声明校验接口尚未接入，草稿和选择已保留。',503)
    if blocking:
        fail('bridge_candidate_invalid','这一版未通过运行声明核对，请联系管理员处理。',422,blocking=blocking)
    catalog=sessions._brief_catalog(conn,user_id=user_id,is_admin=is_admin)
    # A known failed creation may be retried after another confirmation has
    # already created this Skill. Its old create-session cannot become a revise
    # session. Retire that failed anchor and use the same formal revision owner.
    reuse = generation and generation.get('base') == base
    g=deepcopy(generation) if reuse else dict(session_id='gas_'+uuid4().hex, request_id=str(uuid4()),apply_request_id=str(uuid4()))
    if generation and not reuse:
        g['superseded_sessions']=[*generation.get('superseded_sessions', []),
            {k:generation.get(k) for k in ('session_id','request_id','apply_request_id','failed','base')}]
    g.update(bridge_version=VERSION,generation_key=key,created_at=g.get('created_at',forms._question_now()),source_revision=g.get('source_revision',expected_revision),
        source_hash=g.get('source_hash',digest(form.model_dump())),source_form=g.get('source_form',form.model_dump()),
        checkpoint_id=checkpoint['checkpoint_id'],checkpoint_hash=compiled['checkpoint_hash'],confirmation=deepcopy(c),confirmation_hash=state['confirmation_hash'],
        samples=samples,capabilities_hash=capabilities_hash(caps),source_description={k:deepcopy(v) for k,v in caps.items() if k!='packet_runtime'},assembler_version=VERSION,catalog_revision=catalog['catalog_revision'],
        base=base,checks=deepcopy(candidate['skill_spec']['output_schema']['result_contract']['checks']),checks_status='deterministic',
        checks_error=None,checks_review_hash=digest(dict(checkpoint=compiled['checkpoint_hash'],confirmation=c)),
        issues=[],notices=list(dict.fromkeys(w for r in resources for w in r.get('warnings', []))),external_assets=[],candidate=candidate,
        preview=dict(body=candidate['skill_spec']['system_prompt'],bundle_files=deepcopy(candidate['skill_spec']['bundle_files'])),
        route=dict(object_type='skill',runtime_mode='deep_agent',execution_protocol='tool_runtime_v1'))
    if c.get('material_selection') is not None:
        g['material_suggestion']=deepcopy(state['material_suggestion'])
    if c.get('reference_scope') is not None and state.get('reference_suggestion'):
        g['reference_suggestion']=deepcopy(state['reference_suggestion'])
    if c['target']['mode'] == 'author_scope':
        g['target_suggestion']=deepcopy(state['target_suggestion'])
    if (state.get('target_suggestion') or {}).get('target_class'):
        refs = [sample['target_scope_receipt'] for sample in samples]
        g['target_scope_receipts'] = {ref['scope_key']:deepcopy(state['target_scope_receipts'][ref['scope_key']]) for ref in refs}
    if base:
        from app.services.skill_reference_scope_service import build_candidate
        g['reference_basis']=build_candidate(conn,skill_id=base['skill_id'],file_ids=[r['file_id'] for r in checkpoint.get('reference_bindings',[])],
            source=dict(form_draft_id=form_draft_id,source_revision=expected_revision,source_hash=g['source_hash']),
            base=(row.get('generation_json') or {}).get('reference_baseline'),user_id=user_id,is_admin=is_admin,
            inherited_members=workspace_base['members'] if workspace_base else None)
    bundle_state,summary,external=compile_owner.freeze_form_assets(conn,form,g,candidate,previous=previous,user_id=user_id,is_admin=is_admin)
    g.update(bundle_asset_state=bundle_state,bundle_assets=summary,external_assets=external)
    prepared = dict(key=key,candidate=candidate,catalog=g['catalog_revision'],bundle=summary,reference_basis=g.get('reference_basis'))
    if g.get('target_scope_receipts'):
        prepared['target_scope_receipts']={k:v['hash'] for k,v in g['target_scope_receipts'].items()}
    g['prepared_hash']=digest(prepared)
    compile_owner._persist(conn,form_draft_id=form_draft_id,user_id=user_id,generation=g,state='generated')
    return {**compile_owner.project_generation(g),'generation_key':key,'runtime_bridge':dict(checkpoint_id=checkpoint['checkpoint_id'],confirmation_hash=state['confirmation_hash'])}


def validate_bridge_source(conn, source, user_id, *, is_admin=False, candidate=None):
    """A marker is not authority: match PG-owned checkpoint, generation and hash."""
    from app.services import authoring_form_service as forms
    from app.services.authoring_form_assembler import form_candidate_hash
    marker=source.get('runtime_bridge') or {}
    if marker.get('schema_version')!=VERSION or source.get('confirmed') is not True:
        fail('questionnaire_runtime_not_open','这份草稿尚未核准生成版本。')
    load = private_source_context if source.get('workspace_root_id') else _owned_context
    row,checkpoint,caps=load(conn,source.get('form_draft_id'),user_id=user_id,is_admin=is_admin)
    g=_bridge_generation(row,marker.get('generation_key'))
    state=_state(row)
    if (not g or not g.get('started') or g['checkpoint_hash']!=effective_checkpoint_hash(checkpoint)
            or g['confirmation_hash']!=state.get('confirmation_hash') or g['capabilities_hash']!=capabilities_hash(caps)
            or source!=g.get('bridge_source') or form_candidate_hash(g['candidate'])!=source.get('candidate_hash')
            or candidate is not None and form_candidate_hash(candidate)!=source['candidate_hash']):
        fail('bridge_source_changed','检查要求或选择已修改，请重新生成这一版。')
    validate_confirmation(checkpoint,g['confirmation'],caps,complete=True,target_suggestion=g.get('target_suggestion'))
    resolved_inputs = _resolve_confirmed_inputs(conn, checkpoint, caps, g['confirmation'], state, user_id=user_id, complete=True)
    validate_samples(conn,g['confirmation'],caps,user_id=user_id,is_admin=is_admin,prior=g['samples'],
        checkpoint=checkpoint,target_suggestion=g.get('target_suggestion'),state=state,resolved_inputs=resolved_inputs)
    _validate_references(conn,row,checkpoint,user_id=user_id,is_admin=is_admin)
    return g


def generate_bridge(conn, *, form_draft_id, expected_revision, prepared_hash, checks_review_hash, user_id, is_admin=False,
                    store=None, workspace_source=False):
    from app.services import authoring_form_compile_service as owner, general_authoring_session_service as sessions
    from app.services.authoring_form_assembler import form_candidate_hash
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftConflict
    load = private_source_context if workspace_source else _owned_context
    row,checkpoint,caps=load(conn,form_draft_id,user_id=user_id,is_admin=is_admin,expected_revision=expected_revision)
    state=_state(row)
    matches=[g for g in (row.get('generation_json') or {}).get('generations',[]) if g.get('bridge_version')==VERSION and g.get('prepared_hash')==prepared_hash]
    g=deepcopy(matches[0]) if len(matches)==1 else None
    if (not g or g['checkpoint_hash']!=effective_checkpoint_hash(checkpoint) or g['checks_review_hash']!=checks_review_hash
            or g['confirmation_hash']!=state.get('confirmation_hash') or g['capabilities_hash']!=capabilities_hash(caps)):
        fail('bridge_prepare_required','检查要求或选择已修改，请重新查看后生成。')
    if (not g.get('started') and g['confirmation']['target']['mode'] != 'author_scope'
            and not (workspace_source and g['confirmation'].get('calculation_plan'))):
        fail('bridge_target_scope_required', '请先理解检查范围，再采用与你要求一致的范围。', 422)
    validate_confirmation(checkpoint,g['confirmation'],caps,complete=True,target_suggestion=g.get('target_suggestion'))
    resolved_inputs = None
    if g['confirmation']['target']['mode'] == 'author_scope' and (g.get('target_suggestion') or {}).get('target_class'):
        resolved_inputs = _resolve_confirmed_inputs(conn, checkpoint, caps, g['confirmation'], state, user_id=user_id)
    else:
        _resolve_materials(conn,checkpoint,caps,g['confirmation'],state,user_id=user_id)
    validate_samples(conn,g['confirmation'],caps,user_id=user_id,is_admin=is_admin,prior=g['samples'],
        checkpoint=checkpoint,target_suggestion=g.get('target_suggestion'),state=state,resolved_inputs=resolved_inputs)
    resources=_validate_references(conn,row,checkpoint,user_id=user_id,is_admin=is_admin)
    existing=owner._result(conn,g,user_id=user_id,is_admin=is_admin)
    if existing:
        return trial_result(existing,conn=conn)
    from app.services.packet_classification_sources import TARGET_LABEL_MATCHING_KEY, TARGET_LABEL_MATCHING_POLICY
    if any(value.get(TARGET_LABEL_MATCHING_KEY) != TARGET_LABEL_MATCHING_POLICY
           for value in (g.get('target_scope_receipts') or {}).values()):
        fail('bridge_sample_changed','说明书核对规则已更新，请重新查看检查范围后生成。',422)
    if not g.get('bundle_asset_state'):
        fail('form_prepare_required','请先重新核对这一版。')
    from app.services.authoring_bundle_asset_service import verify_upload_sources,restore_bundle,_load_baseline
    verify_upload_sources(conn,g['bundle_asset_state'],user_id=user_id,is_admin=is_admin)
    _load_baseline(restore_bundle(g['bundle_asset_state']))
    catalog=sessions._brief_catalog(conn,user_id=user_id,is_admin=is_admin)
    if catalog['catalog_revision']!=g['catalog_revision']:
        fail('form_catalog_changed','可用能力已经变化，请重新查看后再生成。')
    source=dict(form_draft_id=form_draft_id,session_id=g['session_id'],source_revision=g['source_revision'],source_hash=g['source_hash'],assembler_version=VERSION,
        candidate_hash=form_candidate_hash(g['candidate']),checks_source='deterministic',checks_review_hash=checks_review_hash,external_assets=[],
        prepared_asset_digest=g['bundle_assets']['prepared_asset_digest'],confirmed=True,processing='encounter',
        runtime_bridge=dict(schema_version=VERSION,generation_key=g['generation_key'],checkpoint_id=g['checkpoint_id'],checkpoint_hash=g['checkpoint_hash']))
    if g.get('target_scope_receipts'):
        source['runtime_bridge']['target_scope_receipts']=[dict(scope_key=k,**{field:v[field] for field in ('hash','receipt_hash')})
            for k,v in sorted(g['target_scope_receipts'].items())]
    if workspace_source:
        source['workspace_root_id'] = row['assist_json']['workspace_source']['root_id']
    g.update(started=True,failed=False,bridge_source=source)
    owner._persist(conn,form_draft_id=form_draft_id,user_id=user_id,generation=g)
    try:
        result=owner._apply_generation(conn,form_draft_id=form_draft_id,g=g,source=source,candidate=deepcopy(g['candidate']),resources=resources,
            user_id=user_id,is_admin=is_admin,store=store or GeneralAuthoringDraftStore())
        return trial_result(result,conn=conn)
    except DraftConflict:
        raise
    except Exception:
        conn.rollback()
        if not owner._existing(conn,g,user_id=user_id,is_admin=is_admin):
            g['failed']=True
            owner._persist(conn,form_draft_id=form_draft_id,user_id=user_id,generation=g)
        raise


def trial_result(result, *, conn=None):
    metadata={}
    if conn is not None:
        from app.core.database import fetch_one
        value=fetch_one(conn,"""SELECT version_number,created_at FROM (
            SELECT skill_version_id,created_at,ROW_NUMBER() OVER (ORDER BY created_at,skill_version_id) AS version_number
            FROM skill_versions WHERE skill_id=%s) numbered WHERE skill_version_id=%s""",(result['skill_id'],result['version_id']))
        if value:
            metadata=dict(version_number=int(value['version_number']),created_at=str(value['created_at']))
    return {**result,**metadata,'runtime_bridge':dict(schema_version=VERSION,state='generated_unpublished',input_type='encounter',
        trial=dict(skill_id=result['skill_id'],version_id=result['version_id'],endpoint='/api/v1/skill-editor/'+result['skill_id']+'/versions/'+result['version_id']+'/preview-stream', method='POST', input_key='encounter'))}
