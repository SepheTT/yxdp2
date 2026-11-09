"""Frozen questions and deterministic creation receipts; no I/O or model imports."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from uuid import UUID, uuid5

from app.schemas.authoring_questions import QuestionnaireState, DraftAnswer

SKELETON_VERSION = 'generic_judgement_questions/v1'
MAX_INSTANCES = 20000
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_PROJECTION_BYTES = 16 * 1024 * 1024
BODY_KEYS = ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')
TEMPLATES = {
    'G1.aspects': '这项任务要分别核对哪些方面？',
    'G1.unit': '对【检查方面】，什么算一项独立的判断对象？',
    'G1.include': '哪些【对象或情形】纳入本项？',
    'G1.exclude': '哪些【对象或情形】不纳入本项？',
    'G1.boundary': '任务范围之外或跨越边界的【记录】怎样交代？',
    'G1.inventory': '依据哪份应有清单确认没有漏掉【对象或记录】？',
    'G2.facts': '判断【本项】必须知道哪些事实或字段？',
    'G2.single': '【这个条件】单独成立是否足够支持本项判断？',
    'G2.combine': '【这些条件】之间是什么成立关系？',
    'G2.premise': '【这个条件】成立后，还需要什么背景或适用前提？',
    'G2.purpose': '只有【概括性说明】，能否支持本项判断？',
    'G2.indeterminate': '【结果】只表示范围、界限或多个可能值时，允许判断到哪一步？',
    'G3.roles': '【这类来源】能证明哪种事实？',
    'G3.priority': '多个来源记载【同一字段】时，按什么效力取用？',
    'G3.locator': '怎样在原材料中准确找到【这个字段或条款】？',
    'G3.context': '【表头、脚注或备注】明确作用于哪些条目？',
    'G3.verified': '【识别、转录或转述字段】在什么核实条件下可用于确定判断？',
    'G3.time_role': '【这个时间字段】表示什么事件或载体变化？',
    'G3.window': '【本项】使用什么时间范围？',
    'G3.time_precision': '【时间的格式、精度或先后】不明确时怎样表达和使用？',
    'G3.cutoff': '本次核对使用截至哪个时点的材料？',
    'G3.late': '截止之后收到的【补充或更正】怎样进入任务？',
    'G3.version_use': '已明确效力和替代关系的【各版本或状态】分别怎样取用？',
    'G4.identity': '哪些标识及其唯一范围能证明是同一对象、事件或所属任务？',
    'G4.level': '【组合、分项或派生条目】纳入到哪一层？',
    'G4.group': '哪些属性一致才可以把【多条记录】归入同一组？',
    'G4.duplicate': '已证实同源的【重复载体】怎样去重并保留全部出处？',
    'G4.repeat': '同一对象的【再次发生或重复观察】怎样逐次保留？',
    'G4.join': '什么关联证据足以将【跨行、跨页或分散字段】配成一条？',
    'G4.uncertain_duplicate': '【疑似重复】无法证实时怎样保留和计数？',
    'G4.segment': '【中断或变化】前后的记录怎样分段或合并？',
    'G4.operands': '【这项计算】需要哪些原值？',
    'G4.equivalence': '【不同表达或单位】在什么定义和适用条件下允许等值处理？',
    'G4.formula': '【这项计算或转换】使用什么公式及有出处的参数？',
    'G4.precision': '【原值、比较值和显示值】分别采用什么精度？',
    'G4.summary': '保留逐项记录之后，允许附加什么汇总或变化描述？',
    'G4.count': '【这些不同层级或状态】分别怎样计数？',
    'G5.counterevidence': '哪些例外或反证会推翻【本项判断】？',
    'G5.stage': '【前提或阶段】变化后，原判断是否需要重新作出？',
    'G5.rule_conflict': '【多条适用规则】给出相反处理时怎么办？',
    'G6.missing': '在【此情形】中没有记录【必要字段】时怎么办？',
    'G6.unread': '在【此情形】中【必要材料】还没读完时怎么办？',
    'G6.unreadable': '在【此情形】中【必要字段】看不清或无法解析时怎么办？',
    'G6.conflict': '在【此情形】中【同一事实的不同记载】互相矛盾时怎么办？',
    'G6.invalid': '【本次结果或记录】未完成、被撤回或无效时怎样交代？',
    'G6.ambiguous': '【含义、关联或适用条件】不能唯一确认时怎么办？',
    'G6.impact': '【这个缺口】具体影响哪些字段、条目或判断？',
    'G7.basis': '【本项规则或参数】依据哪份资料、哪个版本、哪一条？',
    'G7.meaning': '资料怎样定义【原始表达、符号、状态或关系】？',
    'G7.applicability': '【这份依据】适用于当前对象的哪些前提已明确？',
    'G7.names': '【术语、代码或别名】怎样与本地名称对应？',
    'G7.value': '【这个门槛或系数】采用什么值，出处在哪里？',
    'G7.unit': '【这个量】的单位、倍率和计量基准是什么？',
    'G7.boundary': '【这个界限】的方向及端点含义是什么？',
    'G7.authority': '谁负责确认【这项事实定义或口径争议】？',
    'G7.change': '【依据或本院决定】变更后，怎样保留适用版本和变更关系？',
    'G7.acceptance': '用什么材料和标准验收【这项任务】符合要求？',
    'G8.labels': '【本项】允许使用哪些结论词？',
    'G8.limits': '【本项结论】能说明什么，不能延伸为哪些其他判断？',
    'G8.na': '什么已确认条件可以证明【本项】不适用？',
    'G8.handoff': '【未决事项或产出】由谁补充、复核或接入既有流程？',
    'G8.notice': '来源已经写出的【提示】怎样保留其原意和出处？',
    'G8.coverage': '未在主结果中展开的【已核条目】怎样留下覆盖凭据？',
    'G8.completeness': '【判断结果】与【字段或证据完整性】怎样分别表达？',
    'G8.overall': '仍有【未纳入、未完成或未决部分】时，整体结论允许怎样说？',
    'G8.structure': '每个判断单位要交付哪些彼此对应的字段？',
    'G8.quote': '每条结论要保留哪一范围的原文和定位才便于复核？',
    'G8.raw_derived': '原始内容与整理、转换后的内容怎样对应展示？',
    'G8.order': '【逐项结果】按什么顺序排列和定位？',
 }
TASK = {'G1.aspects', 'G1.inventory', 'G3.cutoff', 'G3.late', 'G4.count', 'G7.change', 'G7.acceptance', 'G8.overall'}
OUTPUT = {'G8.structure', 'G8.quote', 'G8.raw_derived', 'G8.order'}
CONDITION = {'G2.single', 'G2.combine', 'G2.premise', 'G2.indeterminate', 'G5.counterevidence'}
RELATION = {'G3.roles', 'G3.priority', 'G3.locator', 'G3.context', 'G3.verified', 'G3.time_role', 'G3.time_precision', 'G3.version_use',
            'G4.identity', 'G4.group', 'G4.duplicate', 'G4.repeat', 'G4.join', 'G4.uncertain_duplicate'}
CALCULATION = {'G4.operands', 'G4.equivalence', 'G4.formula', 'G4.precision'}
RULE = {'G7.basis', 'G7.meaning', 'G7.applicability', 'G7.names', 'G7.value', 'G7.unit', 'G7.boundary', 'G7.authority'}
SCENARIO = {'G1.include', 'G1.exclude', 'G1.boundary', 'G4.segment', 'G5.stage', 'G8.na', 'G8.notice'}
RESOLVED = {'confirmed_author', 'confirmed_source', 'confirmed_not_applicable'}


class QuestionError(ValueError):
    def __init__(self, code, status=422, *, question_ids=None):
        self.code, self.status, self.question_ids = code, status, question_ids or []
        super().__init__(code)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def source_item_snapshot(item):
    return {k: item.get(k) for k in ('id', 'text', 'page_no')}


def stable_id(draft_id, template_id, bindings):
    return str(uuid5(UUID(str(draft_id)), template_id + ':' + digest(sorted(bindings))))


def _section(template):
    if template == 'G1.aspects':
        return 'purpose'
    if template.startswith(('G3.', 'G7.')):
        return 'basis'
    if template.startswith('G8.'):
        return 'output'
    if template in {'G2.facts', 'G1.inventory'}:
        return 'input'
    return 'checks'


def _bound_prompt(text, template, bound):
    by_kind = {i['kind']: i['label'] for i in bound}
    aspect = by_kind.get('aspect')
    condition = by_kind.get('condition') or by_kind.get('expression')
    field = by_kind.get('field')
    scenario = by_kind.get('scenario')
    relation = by_kind.get('relationship') or by_kind.get('source')
    rule = next((i['label'] for i in bound if i['kind'] in {'rule', 'parameter', 'field', 'expression', 'dispute'}), None)
    slots = {}
    def bind(labels, value):
        if value:
            slots.update({label: value for label in labels})
    bind(('检查方面', '本项', '本项判断', '本项结论'), aspect)
    bind(('这个条件', '这些条件', '结果'), condition)
    bind(('概括性说明',), by_kind.get('expression'))
    if template == 'G3.window':
        bind(('本项',), field)
    bind(('对象或情形', '记录', '前提或阶段', '提示', '此情形'), scenario)
    bind(('中断或变化',), scenario)
    bind(('同一字段', '这个字段或条款', '表头、脚注或备注', '识别、转录或转述字段', '这个时间字段',
          '时间的格式、精度或先后', '各版本或状态', '必要字段', '必要材料', '同一事实的不同记载',
          '本次结果或记录', '含义、关联或适用条件', '这个缺口'), field)
    bind(('这类来源', '多条记录', '重复载体', '再次发生或重复观察', '跨行、跨页或分散字段', '疑似重复'), relation)
    bind(('这项计算', '这项计算或转换'), by_kind.get('calculation'))
    bind(('不同表达或单位', '原值、比较值和显示值'), by_kind.get('representation'))
    bind(('本项规则或参数', '原始表达、符号、状态或关系', '这份依据', '术语、代码或别名',
          '这个门槛或系数', '这个量', '这个界限', '这项事实定义或口径争议'), rule)
    return re.sub(r'【([^】]+)】', lambda match: '【' + slots.get(match[1], match[1]) + '】', text)


def manifest(draft_id, state):
    """The host owns every instance, including unresolved binding placeholders."""
    items = state['items']
    by_id = {i['id']: i for i in items}
    def selected(kinds, aspect=None):
        return [i for i in items if i['kind'] in kinds and (not aspect or aspect in i['aspect_ids'])]
    aspects = selected({'aspect'})
    questions = []
    manifest_bytes = 0
    def add(template, bound, *, unexpanded=False, custom=None):
        nonlocal manifest_bytes
        if len(questions) >= MAX_INSTANCES:
            raise QuestionError('questionnaire_capacity_exceeded')
        ids = sorted(i['id'] for i in bound)
        tid = template
        text = (custom or {}).get('label') or TEMPLATES.get(tid, '')
        if not text:
            raise QuestionError('questionnaire_unknown_template')
        labels = [i['label'] for i in bound]
        # Keep the frozen question verbatim; the concrete bindings are always visible beside it.
        prompt = _bound_prompt(text, template, bound) + ('（' + '；'.join(labels) + '）' if labels else '')
        target = _section(template) if not custom else custom.get('section', 'checks')
        closure = {i['id']: i for i in bound}
        pending = list(bound)
        while pending:
            item = pending.pop()
            for ref in item['aspect_ids'] + item['scenario_ids'] + item['field_ids'] + item['related_ids']:
                if ref not in closure:
                    closure[ref] = by_id[ref]
                    pending.append(by_id[ref])
            for linked in items:
                if item['id'] in linked['related_ids'] and linked['id'] not in closure:
                    closure[linked['id']] = linked
                    pending.append(linked)
        related_labels = [i['label'] for i in items if i['id'] not in ids and (
            any(i['id'] in b['related_ids'] for b in bound) or any(b['id'] in i['related_ids'] for b in bound))]
        if related_labels:
            prompt += '；关联：' + '；'.join(related_labels)
        snapshot = sorted(deepcopy(list(closure.values())), key=lambda i: i['id'])
        if template == 'G1.aspects':
            snapshot = sorted(deepcopy(items), key=lambda i: i['id'])
        elif template == 'G2.facts':
            snapshot += sorted(selected({'field', 'scenario'}, ids[0] if ids else None), key=lambda i: i['id'])
        qid = stable_id(draft_id, tid, ids)
        questions.append(dict(question_id=qid, template_id=tid, prompt_version=1,
            prompt=prompt, bindings=ids, binding_snapshot=snapshot,
            fingerprint=digest(dict(template=tid, version=1, bindings=snapshot, target=target,
                                    requirement=state['original_requirement'] if tid == 'G1.aspects' else None)),
            unexpanded=unexpanded, pending_reason='unexpanded' if unexpanded else '',
            destination='output_shape' if tid in OUTPUT else ('authoring_only' if tid in {'G7.authority', 'G7.acceptance', 'G8.handoff'} or tid.startswith('scope.') else 'body_section'),
            target_binding=dict(section=target, anchor=qid),
            triggers=[dict(kind=(custom or {}).get('trigger', 'skeleton'))]))
        if state['schema_version'] == 'authoring_questions/v3' and not tid.startswith('scope.'):
            questions[-1]['destination'] = 'body_section'
        manifest_bytes += len(json.dumps(questions[-1], ensure_ascii=False).encode('utf-8'))
        if manifest_bytes > MAX_MANIFEST_BYTES:
            raise QuestionError('questionnaire_capacity_exceeded')
    for tid in TEMPLATES:
        if tid in TASK:
            regs = selected({'inventory'}) if tid == 'G1.inventory' else []
            for r in regs or [None]:
                add(tid, [r] if r else [])
        elif tid in RELATION:
            relations = selected({'source', 'relationship'})
            for rel in relations or [None]:
                fields = [by_id[f] for f in rel['field_ids']] if rel else []
                for f in fields or [None]:
                    add(tid, [x for x in (rel, f) if x], unexpanded=not rel or not f)
        elif tid in CALCULATION:
            for calc in selected({'calculation'}) or [None]:
                reps = [i for i in selected({'representation'}) if calc and calc['id'] in i['related_ids']]
                for rep in reps or [None]:
                    add(tid, [x for x in (calc, rep) if x], unexpanded=not calc or not rep)
        elif tid in RULE:
            kinds = {'expression'} if tid == 'G7.meaning' else ({'parameter'} if tid in {'G7.value', 'G7.unit', 'G7.boundary'} else {'rule', 'parameter', 'field', 'expression', 'dispute'})
            for item in selected(kinds) or [None]:
                add(tid, [item] if item else [], unexpanded=not item)
        else:
            for aspect in aspects or [None]:
                if not aspect:
                    add(tid, [], unexpanded=True)
                    continue
                if tid == 'G2.purpose':
                    summaries = [i for i in selected({'expression'}, aspect['id']) if 'summary' in i.get('roles', [])]
                    for summary in summaries or [None]:
                        add(tid, [aspect] + ([summary] if summary else []))
                elif tid == 'G3.window':
                    time_fields = [i for i in selected({'field'}, aspect['id']) if 'time' in i.get('roles', [])]
                    for field in time_fields or [None]:
                        scenarios = selected({'scenario'}, aspect['id'])
                        if field and field['scenario_ids']:
                            scenarios = [s for s in scenarios if s['id'] in field['scenario_ids']]
                        for scenario in (scenarios or [None]) if field else [None]:
                            add(tid, [i for i in (aspect, field, scenario) if i])
                elif tid in CONDITION:
                    for c in selected({'condition', 'expression'}, aspect['id']) or [None]:
                        add(tid, [aspect] + ([c] if c else []), unexpanded=not c)
                elif tid.startswith('G6.'):
                    for field in selected({'field'}, aspect['id']) or [None]:
                        scenarios = selected({'scenario'}, aspect['id'])
                        if field and field['scenario_ids']:
                            scenarios = [s for s in scenarios if s['id'] in field['scenario_ids']]
                        for scenario in scenarios or [None]:
                            add(tid, [x for x in (aspect, field, scenario) if x], unexpanded=not field or not scenario)
                elif tid in SCENARIO:
                    for s in selected({'scenario'}, aspect['id']) or [None]:
                        add(tid, [aspect] + ([s] if s else []))
                else:
                    add(tid, [aspect])
    for custom in state['custom_questions']:
        if not custom.get('retired'):
            add('custom.' + custom['id'], [by_id[i] for i in custom['bindings']], custom=custom)
    for change in state['scope_requests']:
        if not change.get('confirmed'):
            descendants = [c['label'] for c in state['custom_questions'] if not c.get('retired') and change['item_id'] in c['bindings']]
            proposed = change.get('proposed_item')
            changed_scope = ('；拟修改为：' + proposed['label'] + '；关联：' + '；'.join(by_id[i]['label'] for key in ('aspect_ids', 'scenario_ids', 'field_ids', 'related_ids') for i in proposed[key])
                             + '；角色：' + '、'.join(proposed['roles'])) if proposed else ''
            add('scope.' + change['id'], [by_id[change['item_id']]], custom=dict(label=('是否修改本项名称、角色及关联范围？' if proposed else '是否停止检查这项内容？') + '原因：' + change['reason'] + changed_scope
                + ('；同时停止以下依附问题：' + '；'.join(descendants) if descendants else '')))
    if len(questions) > MAX_INSTANCES:
        raise QuestionError('questionnaire_capacity_exceeded')
    if len({q['question_id'] for q in questions}) != len(questions):
        raise QuestionError('questionnaire_duplicate_instance')
    return questions


def validate_items(state):
    items = state['items']
    ids = {i['id'] for i in items}
    if len(ids) != len(items):
        raise QuestionError('questionnaire_duplicate_item')
    by_id = {i['id']: i for i in items}
    for item in items:
        for key, kind in [('aspect_ids', 'aspect'), ('scenario_ids', 'scenario'), ('field_ids', 'field')]:
            refs = item[key]
            if len(set(refs)) != len(refs) or any(i not in ids or by_id[i]['kind'] != kind for i in refs):
                raise QuestionError('questionnaire_dangling_binding')
        if any(i not in ids or i == item['id'] for i in item['related_ids']):
            raise QuestionError('questionnaire_dangling_binding')
        if item['kind'] in {'field', 'scenario', 'condition'} and not item['aspect_ids']:
            raise QuestionError('questionnaire_aspect_required')
        if any(not set(by_id[s]['aspect_ids']) & set(item['aspect_ids']) for s in item['scenario_ids']):
            raise QuestionError('questionnaire_scenario_binding_invalid')


def answer_for(state, qid):
    from app.services import authoring_question_groups as groups
    if groups.v2(state):
        return deepcopy(groups.current_answer(state, qid))
    return deepcopy(state['answers'].get(qid) or DraftAnswer().model_dump())


def answer_digest(answer):
    return digest(answer)


def effective(draft_id, state, source_valid=None):
    questions = manifest(draft_id, state)
    current = {q['question_id']: q for q in questions}
    from app.services import authoring_question_groups as groups
    last = groups.receipts(state) if groups.v2(state) else {c['question_id']: c for c in state['confirmations']}
    source_valid = source_valid or {}
    invalidated_ids = {e.get('confirmation_id') for e in state['invalidations']}
    result = {}
    visiting = set()
    def visit(qid):
        if qid in result:
            return result[qid]
        if qid in visiting:
            raise QuestionError('questionnaire_reference_cycle')
        visiting.add(qid)
        q, receipt = current.get(qid), last.get(qid)
        valid = bool(q and receipt and receipt['fingerprint'] == q['fingerprint']
                     and receipt['confirmation_id'] not in invalidated_ids
                     and receipt['answer_hash'] == answer_digest(answer_for(state, qid))
                     and groups.receipt_current(state, q, receipt))
        from app.services import authoring_light as light
        if valid and light.is_light(state):
            try:
                light.guard_advanced(state, q, answer_for(state, qid))
            except QuestionError:
                valid = False
        if valid:
            for source in receipt['answer']['sources']:
                if source['kind'] == 'source_text' and not source_valid.get(digest(source), False):
                    valid = False
            for dep, confirmation_id in receipt.get('dependencies', {}).items():
                if not visit(dep) or last.get(dep, {}).get('confirmation_id') != confirmation_id:
                    valid = False
            decision_deps = receipt.get('decision_dependencies', {})
            if not receipt.get('group_confirmation_id') and 'decision_dependencies' not in receipt:
                decision_deps = state.get('direct_dependencies', {}).get(qid, {}).get('bindings', {})
            for did, binding in decision_deps.items():
                decision = state.get('shared_decisions', {}).get(did)
                candidates = [(key, c) for key, c in last.items() if c.get('decision_id') == did
                              and c['confirmation_id'] in (binding or {}).get('receipt_refs', [])]
                if (not decision or not binding or decision['content_revision'] != binding['content_revision']
                        or not any(visit(key) for key, _ in candidates)):
                    valid = False
        visiting.remove(qid)
        result[qid] = valid
        return valid
    for q in questions:
        visit(q['question_id'])
    return questions, result, last


def adopted_text(answer, disposition, impact_cases=None):
    if disposition == 'not_applicable':
        return ''
    text = answer['text']
    if impact_cases:
        from app.services.authoring_question_groups import GAP_NAMES
        text = '\n'.join('／'.join(GAP_NAMES[t] for t in case['gap_types']) + '：' + case['fragment'] for case in impact_cases)
    if disposition == 'source' or any(s['kind'] == 'source_text' for s in answer['sources']):
        refs = []
        for s in answer['sources']:
            if s['kind'] == 'source_text':
                refs.append('资料版本：' + str(s['parse_run_id'] or s['document_ir_hash'] or s['item_hash'])
                    + '；定位：' + str(s['item_id']) + '；原条款：' + s['original_text'] + '；适用说明：' + s['applicability'])
        return '适用范围：' + answer['scope'] + '\n适用前提：' + answer['premise'] + '\n' + text + '\n' + '\n'.join(refs)
    return '适用范围：' + answer['scope'] + '\n适用前提：' + answer['premise'] + '\n' + text


def body_sections(questions, valid, last, *, with_locations=False):
    sections = {k: [] for k in BODY_KEYS}
    shared = {}
    locations = {}
    for q in questions:
        qid = q['question_id']
        c = last.get(qid)
        if valid.get(qid) and c and q['destination'] in {'body_section', 'explicit_reference'} and c['adopted_text']:
            section = q['target_binding']['section']
            if c.get('decision_id'):
                key = (section, c['decision_id'], c['content_revision'])
                entry = shared.setdefault(key, dict(text=c['adopted_text'], ranges=[], question_ids=[]))
                labels = [i['label'] for i in q['binding_snapshot'] if i['id'] in q['bindings']]
                entry['ranges'].append('／'.join(labels) if labels else '整项任务／本模板占位')
                entry['question_ids'].append(qid)
            else:
                locations[qid] = dict(section=section, anchor=qid, paragraph_index=len(sections[section]), text_hash=digest(c['adopted_text']))
                sections[section].append(c['adopted_text'])
    for (section, did, version), entry in shared.items():
        # Deduplicate by decision identity, never by coincidentally identical text.
        text = entry['text'] + '\n采用范围（逐项配对）：' + '；'.join(dict.fromkeys(entry['ranges']))
        for qid in entry['question_ids']:
            locations[qid] = dict(section=section, anchor='decision:' + did + ':' + str(version),
                paragraph_index=len(sections[section]), text_hash=digest(text))
        sections[section].append(text)
    text = {k: '\n\n'.join(parts) for k, parts in sections.items()}
    return (text, locations) if with_locations else text


def projection(draft_id, state, source_valid=None, source_contexts=None):
    from app.services import authoring_question_groups as groups
    grouped = groups.v2(state)
    questions, valid, last = effective(draft_id, state, source_valid)
    instance_aspects = {r['question_id']: {i['id'] for i in r['binding_snapshot'] if i['kind'] == 'aspect'} for r in questions}
    peers = {}
    for r in questions:
        if r['question_id'] in last:
            for aspect_id in instance_aspects[r['question_id']]:
                peers.setdefault(aspect_id, set()).add(r['question_id'])
    projection_bytes = 0
    def deps(answer):
        ids = answer['dependency_question_ids'] + ([answer['reference_question_id']] if answer['reference_question_id'] else [])
        return {qid: last.get(qid, {}).get('confirmation_id') if valid.get(qid) else None for qid in sorted(set(ids))}
    for q in questions:
        qid = q['question_id']
        answer = answer_for(state, qid)
        receipt = last.get(qid)
        q['status'] = (receipt['status'] if valid[qid] else ('stale' if receipt else ('pending' if answer['requested_disposition'] == 'pending' else ('draft' if answer['text'] or answer['reason'] else 'open'))))
        q['answer'] = answer
        q['confirmation'] = receipt if valid[qid] else None
        q['answer_hash'] = answer_digest(answer)
        q['dependencies'] = deps(answer)
        if grouped:
            q['dependencies'].update(groups.forced_parameter_dependencies(state, q, questions, last, valid))
        q['source_hash'] = digest(dict(sources=answer['sources'], dependencies=q['dependencies'],
            **({'registration_scope': groups.member_scope(state, q)} if grouped else {})))
        previous = receipt['adopted_text'] if receipt and valid[qid] else ''
        q['target_before_hash'] = digest(previous)
        q['target_binding']['current_hash'] = q['target_before_hash']
        # Related context stays separately labelled; its placeholders never enter adopted text.
        aspect_ids = instance_aspects[qid]
        related = [] if grouped else [r for r in questions if aspect_ids & set(r['bindings']) and valid.get(r['question_id'])]
        exceptions = [last[r['question_id']]['answer']['text'] or last[r['question_id']]['answer']['reason'] for r in related if r['template_id'] == 'G5.counterevidence']
        missing = [last[r['question_id']]['answer']['text'] or last[r['question_id']]['answer']['reason'] for r in related if r['template_id'].startswith('G6.')]
        q['readback'] = ('适用条件：对【' + answer['scope'] + '】，在【' + answer['premise'] + '】时，【' + answer['text'] + '】。\n'
            + '例外：' + ('；'.join(exceptions) if exceptions else '例外尚未核对') + '。\n'
            + '缺失处理：' + ('；'.join(missing) if missing else '缺失处理待定') + '。')
        q['candidate_text'] = adopted_text(answer, answer['requested_disposition'], state.get('direct_impacts', {}).get(qid) if grouped else None)
        q['readback_hash'] = digest(dict(question=q['fingerprint'], answer=answer, readback=q['readback'], target=q['target_binding'], source=q['source_hash']))
        affected = {k for k, c in last.items() if qid in c.get('dependencies', {})}
        if q['destination'] != 'output_shape':
            for aspect_id in aspect_ids:
                affected.update(key for key in peers.get(aspect_id, set())
                                if not grouped or not groups.explicit_dependencies(state, key, last.get(key)))
        for _ in range(len(last)):
            expanded = affected | {k for k, c in last.items() if affected & set(c.get('dependencies', {}))}
            if expanded == affected:
                break
            affected = expanded
        q['affected_question_ids'] = sorted(affected - {qid})
        if grouped:
            q['family_id'] = groups.FAMILY_BY_TEMPLATE.get(q['template_id'])
            q['resolution_ref'] = groups.current_ref(state, qid)
            binding = state.get('resolution_bindings', {}).get(qid, {})
            q['resolution_kind'] = binding.get('resolution_kind', 'direct' if qid in state['answers'] else 'unresolved')
            q['decision_ref'] = binding.get('decision_id')
            q['scope_ready'] = groups.scope_ready(state, q)
            q['dependencies_complete'] = state.get('direct_dependencies', {}).get(qid, {}).get('complete', False)
            q['dependency_decision_ids'] = state.get('direct_dependencies', {}).get(qid, {}).get('decision_ids', [])
            q['impact_cases'] = state.get('direct_impacts', {}).get(qid, [])
        projection_bytes += len(json.dumps(q if not grouped or not q.get('decision_ref') else
            {k: v for k, v in q.items() if k not in {'answer', 'confirmation', 'readback', 'candidate_text'}}, ensure_ascii=False).encode('utf-8'))
        if projection_bytes > MAX_PROJECTION_BYTES:
            raise QuestionError('questionnaire_capacity_exceeded')
    # Current projected content is always built from receipts, never cached form prose.
    sections, body_locations = body_sections(questions, valid, last, with_locations=True)
    unresolved = [q['question_id'] for q in questions if not valid[q['question_id']]]
    shape = state.get('shape_receipt')
    shape_valid = bool(shape and shape.get('output_decisions') == {q['question_id']: last.get(q['question_id'], {}).get('confirmation_id')
        for q in questions if q['template_id'] in OUTPUT | {'G8.labels'} and valid.get(q['question_id'])}
        and all(valid.get(q['question_id']) for q in questions if q['template_id'] in OUTPUT | {'G8.labels'}))
    complete = not unresolved and any(i['kind'] == 'aspect' for i in state['items']) and shape_valid and not any(not r.get('confirmed') for r in state['scope_requests'])
    summary = dict(skeleton_version=SKELETON_VERSION, questions=questions, total=len(questions),
        unresolved_question_ids=unresolved, unresolved_count=len(unresolved), resolved_count=len(questions)-len(unresolved),
        required_manifest_hash=digest([(q['question_id'], q['fingerprint']) for q in sorted(questions, key=lambda q: q['question_id'])]),
        confirmation_hash=digest(sorted((qid, last[qid]['confirmation_id'], last[qid].get('member_hash'), last[qid].get('content_revision'))
            if grouped else (qid, last[qid]['confirmation_id']) for qid in valid if valid[qid])),
        sections=sections, body_hash=digest(sections), requirements_complete=complete, shape_valid=shape_valid)
    summary['readback_hash'] = digest({k: summary[k] for k in ('required_manifest_hash', 'confirmation_hash', 'body_hash', 'shape_valid')})
    if grouped:
        summary['groups'] = groups.group_projection(draft_id, state, summary, last, valid, source_contexts)
        summary['shared_decisions'] = deepcopy(state['shared_decisions'])
        summary['registration_scopes'] = deepcopy(state['registration_scopes'])
        summary['legacy_confirmation_receipt_count'] = state.get('legacy_confirmation_receipt_count', 0)
        summary['confirmation_count'] = len(state['group_confirmations']) + len(state['confirmations']) - summary['legacy_confirmation_receipt_count']
        answer_units = {('shared', c['decision_id']) if c.get('decision_id') else ('direct', qid)
            for qid, c in last.items() if valid.get(qid)}
        summary['independent_answer_count'] = sum(max(1, len(state['shared_decisions'][key]['impact_cases']))
            if kind == 'shared' else max(1, len(state.get('direct_impacts', {}).get(key, []))) for kind, key in answer_units)
        summary['table_progress'] = dict(total=len(summary['groups']), confirmed=sum(g['status'] == 'confirmed' for g in summary['groups']),
            pending=sum(g['unresolved_count'] > 0 for g in summary['groups']), stale=sum(g['stale_count'] > 0 for g in summary['groups']))
        summary['resolution_map'] = [dict(question_id=r['question_id'], family_id=r.get('family_id'),
            template_id=r['template_id'], bindings=[{k:i[k] for k in ('id','kind','label')} for i in r['binding_snapshot'] if i['id'] in r['bindings']],
            resolution_kind=r.get('resolution_kind'), content_revision=last.get(r['question_id'], {}).get('content_revision'),
            group_confirmation_id=last.get(r['question_id'], {}).get('group_confirmation_id'),
            resolution_ref=r.get('resolution_ref'), decision_id=r.get('decision_ref'), status=r['status'],
            member_hash=last.get(r['question_id'], {}).get('member_hash'), target_binding=r['target_binding'],
            body_location=body_locations.get(r['question_id']), destination=r['destination']) for r in questions]
        for r in questions:
            if r.get('decision_ref'):
                r['answer'] = DraftAnswer().model_dump()
                r['confirmation'] = {'group_confirmation_id': last.get(r['question_id'], {}).get('group_confirmation_id'), 'adopted_text': ''} if valid.get(r['question_id']) else None
                r['candidate_text'] = ''
                r['readback'] = '本项采用表内共用决定；原文、来源、范围及例外见本表完整回读。'
        if len(json.dumps(summary, ensure_ascii=False).encode('utf-8')) > MAX_PROJECTION_BYTES:
            raise QuestionError('questionnaire_capacity_exceeded')
    from app.services import authoring_light as light
    if light.is_light(state):
        summary = light.project(draft_id, state, summary, valid, last, source_contexts)
        if len(json.dumps(summary, ensure_ascii=False).encode('utf-8')) > MAX_PROJECTION_BYTES:
            raise QuestionError('questionnaire_capacity_exceeded')
    return summary


def validate_answer(q, answer, all_questions):
    disposition = answer['requested_disposition']
    if disposition == 'pending':
        raise QuestionError('questionnaire_pending', question_ids=[q['question_id']])
    if disposition == 'not_applicable':
        if not answer['reason'].strip() or not answer['impact'].strip():
            raise QuestionError('questionnaire_na_reason_required')
        if q['template_id'] in {'G1.aspects', 'G2.facts'} or q['template_id'] in OUTPUT:
            raise QuestionError('questionnaire_inventory_confirmation_required')
        return
    if q['unexpanded']:
        raise QuestionError('questionnaire_bindings_unexpanded', question_ids=[q['question_id']])
    if not answer['text'].strip() or not answer['scope'].strip() or not answer['premise'].strip():
        raise QuestionError('questionnaire_answer_scope_required')
    if (q['template_id'] == 'G2.facts' and not any(i['kind'] == 'field' for i in q['binding_snapshot'])
            and not answer.get('empty_inventory_reason', '').strip()):
        raise QuestionError('questionnaire_empty_inventory_reason_required')
    if any(s['kind'] == 'assistant_suggestion' for s in answer['sources']):
        raise QuestionError('questionnaire_candidate_not_adopted')
    if disposition == 'author':
        if not answer['sources'] or any(s['kind'] != 'author_text' for s in answer['sources']):
            raise QuestionError('questionnaire_author_source_required')
        # Sources cover each exact fragment; no silent whole-answer provenance relabelling.
        if ''.join(s['fragment'] for s in answer['sources']) != answer['text']:
            raise QuestionError('questionnaire_source_fragments_incomplete')
        if any(s['fragment'] != s['original_text'] for s in answer['sources']):
            raise QuestionError('questionnaire_author_text_changed')
    if disposition == 'source':
        if not answer['sources'] or any(s['kind'] != 'source_text' for s in answer['sources']):
            raise QuestionError('questionnaire_source_required')
        if ''.join(s['fragment'] for s in answer['sources']) != answer['text']:
            raise QuestionError('questionnaire_source_fragments_incomplete')
        if any(not s['context_checked'] or not s['applicability'].strip() for s in answer['sources']):
            raise QuestionError('questionnaire_source_context_required')
    indexed = {r['question_id']: r for r in all_questions}
    deps = answer['dependency_question_ids'] + ([answer['reference_question_id']] if answer['reference_question_id'] else [])
    if q['question_id'] in deps or any(d not in indexed for d in deps):
        raise QuestionError('questionnaire_dangling_reference')
    if any(indexed[d]['status'] not in RESOLVED for d in deps):
        raise QuestionError('questionnaire_reference_stale')
    if disposition == 'reference':
        ref = indexed.get(answer['reference_question_id'])
        if not ref or ref['status'] not in RESOLVED or ref['answer']['requested_disposition'] == 'not_applicable':
            raise QuestionError('questionnaire_reference_invalid')
        if answer['text'] != ref['answer']['text'] or answer['sources'] != ref['answer']['sources']:
            raise QuestionError('questionnaire_reference_text_changed')
    def walk(qid, seen):
        if qid in seen:
            raise QuestionError('questionnaire_reference_cycle')
        a = indexed[qid]['answer']
        for child in a['dependency_question_ids'] + ([a['reference_question_id']] if a['reference_question_id'] else []):
            if child not in indexed:
                raise QuestionError('questionnaire_dangling_reference')
            walk(child, seen | {qid})
    walk(q['question_id'], set())
    if q['template_id'] == 'G8.labels':
        labels = answer['labels']
        if not labels or len(set(labels)) != len(labels) or any(not v.strip() or len(v) > 40 or v not in answer['text'] for v in labels):
            raise QuestionError('questionnaire_labels_required')
