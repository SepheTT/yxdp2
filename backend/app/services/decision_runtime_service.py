"""Host decision facts, delivery verification and immutable result projection.

Only the finite executor makes decisions. This module does no model/network I/O.
"""
from __future__ import annotations

from copy import deepcopy
import json

from app.schemas.decision import Fact
from app.services.decision_rules import execute
from app.services.decision_rules.common import data, option_values
from app.services import decision_rules_lifecycle as lifecycle

NAME = 'submit_decision_inputs'
STATUSES = ['value', 'absent', 'incomplete', 'unreadable', 'conflict']


def input_signature(rules):
    # Include extraction semantics, options and units, exclude scoring/defaults.
    keys = ('id', 'type', 'label', 'instruction', 'source', 'binding', 'options', 'unit', 'domain', 'meaning', 'precision', 'evidence')
    def signature(node):
        value = {k: deepcopy(node[k]) for k in keys if k in node}
        if node.get('options'):
            value['options'] = [dict(id=o['id'], label=o['label']) for o in node['options']]
        if node['type'] == 'events':
            value['items'] = [signature(n) for n in node['items']]
        return value
    return [signature(n) for n in data(rules)['inputs']]


def _description(node):
    text = f"{node['label']}：{node['instruction']}"
    if node.get('meaning'):
        precision = {'minute': '分钟', 'second': '秒', 'hour': '小时', 'day': '日期'}[node['precision']]
        text += f"；时间指的是{node['meaning']}，请写完整日期和时刻（精确到{precision}）"
    if node.get('unit'):
        text += '；单位：' + node['unit']
    if node.get('options'):
        text += '；可选项：' + '、'.join(f"{o['label']}（提交选项编号{json.dumps(v, ensure_ascii=False)}）" for o, v in zip(node['options'], option_values(node)))
    return text


def _fact_schema(node):
    kind = node['type']
    if kind == 'events':
        fields = {n['id']: _fact_schema(n) for n in node['items'] if n['source'] != 'user_field'}
        value = dict(type='array', items=dict(type='object', properties=dict(
            status=dict(type='string', enum=STATUSES),
            value=dict(type='object', properties=fields, additionalProperties=False),
            sources=dict(type='array', items=_source_schema())), required=['status'], additionalProperties=False))
    elif kind == 'choice':
        value = dict(enum=option_values(node))
    else:
        value = dict(type={'boolean': 'boolean', 'number': 'number', 'datetime': 'string'}[kind])
        if kind == 'number' and node.get('domain'):
            domain = node['domain']
            if domain.get('integer'):
                value['type'] = 'integer'
            for src, dst in (('min', 'minimum'), ('max', 'maximum')):
                if domain.get(src) is not None:
                    value[dst] = domain[src]
    return dict(type='object', description=_description(node), properties=dict(
        status=dict(type='string', enum=STATUSES, description='value有值、absent确认没有、incomplete没查完、unreadable看不清、conflict相互矛盾'),
        value=value, sources=dict(type='array', items=_source_schema(), description='本次已读到的材料编号；可附原文或已交付起止位置')),
        required=['status'], additionalProperties=False)


def _source_schema():
    return dict(type='object', properties=dict(source_ref=dict(type='string'), quote=dict(type='string'),
        subrange=dict(type='object', properties=dict(start=dict(type='integer', minimum=0), end=dict(type='integer', minimum=1)),
                      required=['start', 'end'], additionalProperties=False)), required=['source_ref'], additionalProperties=False)


class DecisionSession:
    def __init__(self, version, *, run_id, run_inputs=None, original_text='', dispatch=None):
        self.version, self.run_id = version, run_id
        self.rules = lifecycle.read_bundle_rules(version)
        if self.rules is None:
            raise ValueError('这个技能版本没有评分规则')
        self.run_inputs = deepcopy(run_inputs or {})
        self.version_hash = version.get('_decision_version_hash') or lifecycle.version_fingerprint(version)
        self.dispatch = dispatch
        self.submitted = {}
        self.submission_count = 0
        self.materials = {}
        self.material_metadata = {}
        self.source_catalog = {}
        if original_text:
            self.materials['run_input'] = str(original_text)
            self.material_metadata['run_input'] = dict(source_kind='run_input')

    def schema(self):
        props = {n['id']: _fact_schema(n) for n in self.rules['inputs'] if n['source'] != 'user_field'}
        return dict(type='function', function=dict(name=NAME,
            description='提交查到的事实和出处。只报事实和出处，不要自己算分、定级或下结论。每项按说明填写；事件逐次列出。用户填写的项由系统绑定，不要提交。可分次补交，同一项以最后一次为准。当前输入正文的材料编号为 run_input；上传文件使用读取结果的 decision_source_ref；病历/知识资料使用工具返回的 source_ref。',
            parameters=dict(type='object', properties=dict(inputs=dict(type='object', properties=props, additionalProperties=False)),
                            required=['inputs'], additionalProperties=False)))

    def submit(self, args):
        inputs = args.get('inputs') if isinstance(args, dict) and set(args) == {'inputs'} else None
        allowed = {n['id'] for n in self.rules['inputs'] if n['source'] != 'user_field'}
        if not isinstance(inputs, dict) or set(inputs) - allowed:
            return dict(ok=False, error='请只提交本工具列出的事实项，用户填写项由系统绑定')
        self.submitted.update(deepcopy(inputs))
        self.submission_count += 1
        return dict(ok=True, accepted_input_ids=list(inputs), notice='事实已收下，系统会核对出处并计算；这不是结论提交。')

    def needs_submission(self):
        return not self.submitted and any(n['source'] != 'user_field' for n in self.rules['inputs'])

    def read_upload(self, executor, args):
        payload = json.loads(executor(args))
        if payload.get('ok') is True and payload.get('content'):
            # One id per actual read, never grant access to the unread file tail.
            ref = f"upload_{len(self.materials)}"
            self.materials[ref] = payload['content']
            self.material_metadata[ref] = dict(source_kind='upload', file_id=payload.get('file_id'))
            payload['decision_source_ref'] = ref
        return payload

    def _remember_source(self, ref, value):
        entries = self.source_catalog.setdefault(ref, [])
        if value not in entries:
            entries.append(deepcopy(value))
        return True

    def source_valid(self, source):
        if not isinstance(source, dict) or not isinstance(source.get('source_ref'), str):
            return False
        ref, quote, span = source['source_ref'], source.get('quote'), source.get('subrange')
        if (set(source) - {'source_ref', 'quote', 'subrange'} or quote is not None and not isinstance(quote, str)
                or span is not None and (not isinstance(span, dict) or set(span) != {'start', 'end'}
                    or type(span['start']) is not int or type(span['end']) is not int or not 0 <= span['start'] < span['end'])):
            return False
        def in_text(text):
            if span is not None:
                if (not isinstance(span, dict) or type(span.get('start')) is not int or type(span.get('end')) is not int
                        or not 0 <= span['start'] < span['end'] <= len(text)):
                    return False
                return not quote or quote in text[span['start']:span['end']]
            return not quote or quote in text
        if ref in self.materials:
            text = self.materials[ref]
            if not in_text(text): return False
            start, end = (span['start'], span['end']) if span else (0, len(text))
            return self._remember_source(ref, dict(self.material_metadata[ref], source_ref=ref,
                start=start, end=end, excerpt=text[start:end]))
        ctx = self.dispatch
        if ctx is None:
            return False
        registry = getattr(ctx, 'knowledge_receipt_registry', None)
        if registry is not None and registry.run_id == self.run_id:
            if ref in registry.delivery_windows:
                if span is None:
                    window = registry.delivery_windows[ref]
                    matched = [registry.resolve_window(ref, start=a, end=b, quote=quote)[0]
                               for a, b in window['sent_ranges']]
                    return any(self._remember_source(ref, piece) for piece in matched if piece is not None)
                resolved, error = registry.resolve_window(ref,
                    start=span.get('start') if isinstance(span, dict) else None,
                    end=span.get('end') if isinstance(span, dict) else None, quote=quote)
                return resolved is not None and not error and self._remember_source(ref, resolved)
            from app.services.patient_record_result_contract import _basis_ref
            receipt, error = _basis_ref(registry, self.run_id, dict(source_ref=ref))
            if receipt is not None and not error:
                return in_text(receipt.get('excerpt') or '') and self._remember_source(ref, receipt)
        record = getattr(ctx, 'decision_record_input', None)
        delivery = getattr(record, 'delivery', None)
        if delivery is not None and delivery.ranges.get(ref):
            from app.services.patient_record_result_contract import _record_ref
            claim = dict(source_ref=ref)
            if span is not None:
                claim['subrange'] = span
            resolved, error = _record_ref(record.conn, self.run_id, claim, model_delivery=delivery)
            if error or resolved is None:
                return False
            if quote:
                pos = resolved['excerpt'].find(quote)
                while pos >= 0:
                    start = resolved['start'] + pos
                    if delivery.allows(ref, start, start + len(quote)):
                        return self._remember_source(ref, dict(resolved, start=start, end=start+len(quote), excerpt=quote))
                    pos = resolved['excerpt'].find(quote, pos + 1)
                return False
            if span is not None:
                return delivery.allows(ref, resolved['start'], resolved['end']) and self._remember_source(ref, resolved)
            accepted = False
            for a, b in delivery.ranges[ref]:
                if resolved['start'] <= a < b <= resolved['end']:
                    piece = dict(resolved, start=a, end=b, excerpt=resolved['excerpt'][a-resolved['start']:b-resolved['start']])
                    accepted = self._remember_source(ref, piece)
            return accepted
        return False

    def _binding(self, node):
        from app.services.decision_input_fields import bound_value, scalar_value
        inputs = self.run_inputs.get('general_input', self.run_inputs)
        value = scalar_value(node, bound_value(inputs, node.get('binding') or node['id']))
        if value is None:
            return dict(status='incomplete', sources=[])
        def host_fact(definition, raw):
            if definition['type'] == 'events' and isinstance(raw, list):
                raw = [dict(status='value', value={n['id']: host_fact(n, event[n['id']])
                            if n['id'] in event else dict(status='incomplete', sources=[]) for n in definition['items']}, sources=[])
                       if isinstance(event, dict) else dict(status='unreadable', sources=[]) for event in raw]
            return dict(status='value', value=deepcopy(raw), sources=[])
        return host_fact(node, value)

    def facts(self):
        self.source_catalog = {}
        audits = []
        def accept(node, raw, path, inherited=(), host_bound=False):
            reported = None if host_bound else deepcopy(raw)
            reason = None
            if node['source'] == 'user_field' and not host_bound:
                raw = self._binding(node)
                host_bound = True
            if raw is None:
                raw = dict(status='incomplete', sources=[])
                reason = '模型未提交事实' if self.needs_submission() else '没有提交这项事实'
            try:
                fact = Fact.model_validate(raw).model_dump()
            except (ValueError, TypeError):
                fact = dict(status='unreadable', value=None, sources=[])
                reason = '提交的事实格式不正确'
            sources = fact['sources'] or list(inherited)
            fact['sources'] = deepcopy(sources)
            if node['evidence'] != 'user_value' and not host_bound:
                # Missing submissions remain incomplete; an explicit absent must
                # also be grounded, otherwise defaults would conceal bad refs.
                if sources and not all(self.source_valid(s) for s in sources):
                    fact.update(status='unreadable', value=None)
                    reason = '出处不是本次真实交付的材料或超出已读区间'
                elif (not sources and fact['status'] in ('value', 'absent')
                      and not (node['type'] == 'events' and fact['status'] == 'value' and isinstance(fact['value'], list) and fact['value'])):
                    fact.update(status='unreadable', value=None)
                    reason = '没有可核对的出处'
            if fact['status'] == 'value':
                from app.services.decision_rules.executor import _Engine
                typed = _Engine(self.rules, {}).typed(node, fact['value'])
                if not typed.known:
                    fact.update(status='unreadable', value=None)
                    reason = '；'.join(typed.reasons)
                elif node['type'] == 'choice':
                    fact['value'] = typed.value
            if node['type'] == 'events' and fact['status'] == 'value':
                events = []
                for index, event in enumerate(fact['value']):
                    reported_event = None if host_bound else deepcopy(event)
                    event_reason = None
                    # Preserve unknown whole events; children are verified separately.
                    try:
                        event = Fact.model_validate(event).model_dump()
                    except (ValueError, TypeError):
                        event = dict(status='unreadable', value=None, sources=[])
                        event_reason = '事件格式不正确'
                    if event['status'] == 'value' and isinstance(event['value'], dict):
                        event['value'] = {n['id']: accept(n, event['value'].get(n['id']), f"{path}[{index}].{n['id']}", event['sources'] or sources, host_bound)
                                          for n in node['items']}
                    elif event['status'] == 'value':
                        event.update(status='unreadable', value=None)
                        event_reason = '事件没有按项提交事实'
                    if event['sources'] and not all(self.source_valid(s) for s in event['sources']):
                        event.update(status='unreadable', value=None)
                        event_reason = '事件出处不是本次真实交付的材料'
                    audits.append(dict(input_id=f'{path}[{index}]', reported=reported_event,
                        accepted=deepcopy(event), degradation_reason=event_reason))
                    events.append(event)
                fact['value'] = events
            audits.append(dict(input_id=path, reported=reported, accepted=deepcopy(fact), degradation_reason=reason))
            return fact
        facts = {n['id']: accept(n, self.submitted.get(n['id']), n['id']) for n in self.rules['inputs']}
        return facts, audits

    def calculate(self):
        facts, audit = self.facts()
        result = execute(self.rules, facts)
        if self.needs_submission():
            result['conclusion'] = dict(id='manual', label='待人工判断', reasons=['模型未提交事实，无法按规则完成判断'])
            result['trace'].append(dict(step='fact_submission_gate', node_id='conclusion',
                result=deepcopy(result['conclusion'])))
        from app.services.decision_result_presentation import confirmed_score_summary
        result['confirmed_summary'] = confirmed_score_summary(self.rules, result)
        record = getattr(self.dispatch, 'decision_record_input', None)
        ranges = getattr(getattr(record, 'delivery', None), 'ranges', {})
        registry = getattr(self.dispatch, 'knowledge_receipt_registry', None)
        from app.services.evidence_floor_service import delivered_sources
        material_delivered = bool(self.materials or ranges or (registry is not None and registry.run_id == self.run_id
            and (any(w['actually_sent'] for w in registry.delivery_windows.values()) or
                 not registry.windowed_delivery and delivered_sources(registry))))
        return dict(schema_version='decision_result/v1', **result,
            rules=deepcopy(self.rules), accepted_facts=facts, input_audit=audit, source_catalog=deepcopy(self.source_catalog),
            input_signature=input_signature(self.rules), submission_count=self.submission_count,
            version_hash=self.version_hash,
            sources_verified=not any(a['degradation_reason'] for a in audit),
            actual_material=material_delivered)


def attach_decision(result, session):
    decision = session.calculate()
    obj = result.get('output_object')
    obj = deepcopy(obj) if isinstance(obj, dict) else {}
    prior = obj.get('decision') or {}
    supplement = prior.get('supplementary_output', result.get('output') or '')
    decision['supplementary_output'] = supplement
    decision['completed'] = result.get('status', 'success') == 'success'
    decision['run_id'] = session.run_id
    decision['skill_version_id'] = session.version.get('skill_version_id')
    obj['decision'] = decision
    result.update(output_object=obj, decision_active=True)
    conclusion = decision['conclusion']
    if conclusion['id'] == 'manual':
        result['verification_status'] = 'needs_manual'
    key_scores = [n for n in session.rules['calculations'] if n['op'] == 'sum'
                  and decision['calculations'].get(n['id']) is not None][-2:]
    scores = '；'.join(f"{n['label']}：{decision['calculations'][n['id']]}" for n in key_scores)
    heading = '结论：' + conclusion['label'] + ('。' + scores if scores else '')
    if conclusion.get('reasons'):
        heading += '。需要人工核对：' + '；'.join(conclusion['reasons'])
    result['output'] = heading + ('\n\n补充说明（不参与评分）：\n' + supplement if supplement else '')
    result.setdefault('trace', {})['decision_trial'] = dict(schema_version='decision_trial/v1',
        rules_hash=decision['rules_hash'], version_hash=decision['version_hash'], executor_version=decision['executor_version'],
        actual_material=decision['actual_material'], sources_verified=decision['sources_verified'],
        completed=decision['completed'], conclusion=conclusion['label'],
        fact_snapshot=fact_snapshot(decision))
    return result


def fact_snapshot(decision):
    return dict(schema_version='decision_facts/v1', inputs=deepcopy(decision['accepted_facts']),
        input_signature=deepcopy(decision['input_signature']), rules_hash=decision['rules_hash'], sources_verified=decision['sources_verified'], completed=decision['completed'],
        conclusion=deepcopy(decision['conclusion']), calculations=deepcopy(decision['calculations']))


def recompute_example(snapshot, new_rules, expected=None):
    rules = data(new_rules)
    def comparable_signature(signature):
        if not isinstance(signature, list):
            return signature
        signature = deepcopy(signature)
        for node in signature:
            if not isinstance(node, dict):
                return None
            if node.get('options'):
                node['options'] = [dict(id=o['id'], label=o['label']) for o in node['options']]
            if node.get('items'):
                node['items'] = comparable_signature(node['items'])
        return signature
    if (not isinstance(snapshot, dict) or snapshot.get('schema_version') != 'decision_facts/v1'
            or comparable_signature(snapshot.get('input_signature')) != input_signature(rules)
            or not isinstance(snapshot.get('inputs'), dict)
            or set(snapshot['inputs']) != {n['id'] for n in rules['inputs']}):
        return dict(status='needs_trial', message='输入定义有变化或事实快照不完整，需要重新试跑')
    facts = deepcopy(snapshot['inputs'])
    old_nodes = {n['id']: n for n in snapshot['input_signature']}
    def complete(nodes, facts, old_definitions):
        for node in nodes:
            raw = facts.get(node['id'])
            try:
                fact = Fact.model_validate(raw)
            except (ValueError, TypeError):
                return False
            if node['type'] == 'choice' and fact.status == 'value':
                from app.schemas.decision_choice import choice_id
                try:
                    prior = old_definitions.get(node['id'], node)
                    selected = choice_id(prior, fact.value)
                    choice_id(node, selected)
                    raw['value'] = selected
                except ValueError:
                    return False
            if node['type'] == 'events' and fact.status == 'value':
                if not isinstance(fact.value, list): return False
                for raw_event in fact.value:
                    try:
                        event = Fact.model_validate(raw_event)
                    except (ValueError, TypeError):
                        return False
                    if event.status == 'value' and (not isinstance(event.value, dict) or not complete(node['items'], raw_event['value'], {n['id']:n for n in old_definitions.get(node['id'], node).get('items', [])})):
                        return False
        return True
    if not complete(rules['inputs'], facts, old_nodes):
        return dict(status='needs_trial', message='事实快照缺字段或旧选项值无法唯一识别，需要重新试跑')
    result = execute(rules, facts)
    old = expected if expected is not None else (snapshot.get('conclusion') or {}).get('label')
    return dict(status='recomputed', previous_conclusion=old, conclusion_changed=result['conclusion']['label'] != old,
        calculations_changed=result['calculations'] != snapshot.get('calculations'), result=result)


def batch_projection(items, *, rules=None):
    projection = dict(schema_version='decision_batch/v1', total=len(items), completed=0, manual=0, unfinished=0, conclusions={}, checks={})
    for option in (rules or {}).get('conclusion', {}).get('options', []):
        projection['conclusions'][option['id']] = dict(label=option['label'], count=0)
    for item in items:
        d = item.get('decision')
        if item.get('execution_status') != 'success' or not d or not d.get('completed'):
            projection['unfinished'] += 1
            continue
        for option in d['rules']['conclusion']['options']:
            projection['conclusions'].setdefault(option['id'], dict(label=option['label'], count=0))
        projection['completed'] += 1
        c = item.get('effective_conclusion') or d['conclusion']
        if c['id'] == 'manual': projection['manual'] += 1
        else:
            bucket = projection['conclusions'].setdefault(c['id'], dict(label=c['label'], count=0))
            bucket['count'] += 1
        labels = {c['id']: c for c in d['rules']['checks']}
        for key, check in d['checks'].items():
            definition = labels[key]
            bucket = projection['checks'].setdefault(key, dict(label=definition['label'], category=definition.get('category'), records=0, occurrences=0, unknown_records=0))
            hits = check['hit_count']
            bucket['records'] += int(bool(hits))
            bucket['occurrences'] += hits or 0
            bucket['unknown_records'] += int(check['unknown_count'] != 0)
    return projection
