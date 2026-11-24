"""Host decision facts, delivery verification and immutable result projection.

Only the finite executor makes decisions. This module does no model/network I/O.
"""
from __future__ import annotations

from copy import deepcopy
import json
import re

from app.schemas.decision import Fact
from app.services.decision_rules import execute
from app.services.decision_rules.common import data, option_values
from app.services import decision_rules_lifecycle as lifecycle

NAME = 'submit_decision_inputs'
STATUSES = ['value', 'absent', 'incomplete', 'unreadable', 'conflict']


def _quote_range(text, quote):
    """Ordered literal excerpts, with only whitespace and ellipsis gaps ignored.

    Keep original offsets: a match must still fit inside the delivered range.
    No punctuation, case, Unicode-width or mathematical notation conversion.
    """
    if not quote:
        return 0, len(text)
    offsets = [i for i, char in enumerate(text) if not char.isspace()]
    compact = ''.join(text[i] for i in offsets)
    parts = [''.join(part.split()) for part in re.split(r'…{2,}|\.{3,}', quote)]
    parts = [part for part in parts if part]
    if not parts:
        return None
    cursor, first = 0, None
    for part in parts:
        found = compact.find(part, cursor)
        if found < 0:
            return None
        if first is None:
            first = found
        cursor = found + len(part)
    return offsets[first], offsets[cursor - 1] + 1


def input_signature(rules):
    # Include extraction semantics, options and units, exclude scoring/defaults.
    keys = ('id', 'type', 'label', 'instruction', 'source', 'binding', 'options', 'unit', 'domain', 'meaning', 'precision', 'evidence', 'max_length')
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
    value['description'] = {
        'boolean': '提交 JSON true 或 false，不要写字符串。',
        'number': '提交 JSON 数字，单位见本项说明，不要把单位写入 value。',
        'datetime': '提交完整日期和时刻，格式 YYYY-MM-DDTHH:mm[:ss]，精度见本项说明。',
        'choice': '原样提交可选项编号，不要提交标签或自行创造选项。',
        'events': '逐次提交事件，每次按 status、value（各子项事实）、sources 填写。',
    }[kind]
    return dict(type='object', description=_description(node), properties=dict(
        status=dict(type='string', enum=STATUSES, description='仅限 value有值、absent确认没有、incomplete没查完或资料不足、unreadable看不清、conflict相互矛盾；no_data不是合法状态。选项编号写入value，不能写入status。'),
        value=value, sources=dict(type='array', items=_source_schema(), description='本次已读到的材料编号；quote须逐字摘录，可忽略空白或用……/...省略中间文字，各段必须在同一已交付材料内按原文顺序出现；不要改写符号。subrange是原文字符起止位置。')),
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
        self.material_sent = {}
        self.material_metadata = {}
        self.source_catalog = {}
        self.delivery = None
        if original_text:
            self.materials['run_input'] = str(original_text)
            self.material_metadata['run_input'] = dict(source_kind='run_input')
        from app.services.decision_fact_collection import DecisionFactCollection
        self.collection = DecisionFactCollection(self)

    def schema(self, input_ids=None):
        from app.services.decision_fact_collection import GAP_SCHEMA
        props = {n['id']: _fact_schema(n) for n in self.rules['inputs'] if n['source'] != 'user_field'
                 and (input_ids is None or n['id'] in input_ids)}
        if self.collection.active:
            for prop in props.values():
                prop['properties']['gap'] = deepcopy(GAP_SCHEMA)
        def shared_descriptions(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in ('status', 'sources') and isinstance(child, dict):
                        child.pop('description', None)
                    shared_descriptions(child)
            elif isinstance(value, list):
                for child in value:
                    shared_descriptions(child)
        if self.collection.active:
            shared_descriptions(props)
        return dict(type='function', function=dict(name=NAME,
            description='提交查到的事实和出处。只报事实和出处，不要自己算分、定级或下结论。每项按说明填写；事件逐次列出。用户填写的项由系统绑定，不要提交。可分次补交，'
                + ('同一项以最后一次核验通过为准。' if self.collection.active else '同一项以最后一次为准。')
                + 'status仅限value/absent/incomplete/unreadable/conflict，选项编号写入value。sources.quote逐字摘录，只忽略空白并允许……/...按序省略；subrange为原文字符起止位置。当前输入正文的材料编号为 run_input；上传文件使用读取结果的 decision_source_ref；病历/知识资料使用工具返回的 source_ref。',
            parameters=dict(type='object', properties=dict(inputs=dict(type='object', properties=props, additionalProperties=False)),
                            required=['inputs'], additionalProperties=False)))

    def submit(self, args):
        inputs = args.get('inputs') if isinstance(args, dict) and set(args) == {'inputs'} else None
        allowed = {n['id'] for n in self.rules['inputs'] if n['source'] != 'user_field'}
        if not isinstance(inputs, dict) or set(inputs) - allowed:
            return dict(ok=False, error='请只提交本工具列出的事实项，用户填写项由系统绑定')
        if not self.collection.active:
            # Preview/snapshot sessions keep last-submission semantics. Only
            # the live batch loop owns correction rollback and progress gates.
            self.submitted.update(deepcopy(inputs))
            self.submission_count += 1
            return dict(ok=True, accepted_input_ids=list(inputs), notice='事实已收下，系统会核对出处并计算；这不是结论提交。')
        previous = deepcopy(self.submitted)
        previous_facts, previous_audit = self.facts()
        prior_errors = {a['input_id'].split('[')[0].split('.')[0] for a in previous_audit if a['degradation_reason']}
        gaps = {key: raw.get('gap') for key, raw in inputs.items() if isinstance(raw, dict) and 'gap' in raw}
        self.submitted.update({key: {k: deepcopy(v) for k, v in raw.items() if k != 'gap'}
                               if isinstance(raw, dict) else deepcopy(raw) for key, raw in inputs.items()})
        self.submission_count += 1
        facts, audit = self.facts()
        errors, accepted = {}, []
        for key in inputs:
            issues = [a for a in audit if a['degradation_reason'] and
                      (a['input_id'] == key or a['input_id'].startswith((key+'.', key+'[')))]
            gap_error = self.collection.gap_error(gaps[key]) if key in gaps else None
            if gap_error:
                issues.append(dict(input_id=key, degradation_reason=gap_error, source_errors=[]))
            if issues:
                errors[key] = issues
                self.collection.corrections[key] = issues
                # Failed corrections never destroy a previously verified value.
                if key in previous and key not in prior_errors:
                    self.submitted[key] = previous[key]
            else:
                accepted.append(key)
                corrected = key in self.collection.corrections
                self.collection.corrections.pop(key, None)
                self.collection.stalled.pop(key, None)
                if key in gaps and facts[key]['status'] in ('incomplete', 'unreadable', 'conflict'):
                    if key not in self.collection.gaps or corrected:
                        self.collection.revision += 1
                    self.collection.gaps[key] = deepcopy(gaps[key])
                else:
                    self.collection.gaps.pop(key, None)
                if facts[key]['status'] in ('value', 'absent') and (
                        corrected or key in prior_errors or any(previous_facts[key].get(field) != facts[key].get(field)
                                                               for field in ('status', 'value'))):
                    self.collection.revision += 1
        self.collection.attempts.append(dict(submission=self.submission_count,
            before={key: previous.get(key) for key in inputs},
            reported=deepcopy(inputs), after={key: deepcopy(self.submitted[key]) for key in inputs},
            accepted_input_ids=accepted, errors=deepcopy(errors)))
        coverage = self.collection.coverage()
        return dict(ok=not bool(errors), accepted_input_ids=accepted, errors=errors,
            pending_input_ids=[k for k, v in coverage.items() if v['state'] in ('pending', 'needs_correction', 'stalled')],
            coverage=coverage, notice='已逐项核对；修正错误后继续当前批，未查完不能作为真实缺口结束。')

    def needs_submission(self):
        if self.collection.active:
            return bool(self.collection.pending())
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

    def bind_delivery(self, loop_budget, steps):
        """Observe the same transport boundary as record/table consumers."""
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        registry = self.dispatch.knowledge_receipt_registry
        if registry is None:
            registry = HostReceiptRegistry(request_id=self.run_id, run_id=self.run_id, scope=SCOPE_SKILL_KB)
            self.dispatch.knowledge_receipt_registry = registry
        registry.windowed_delivery = True
        self.delivery = DocumentDelivery(registry, loop_budget, steps)
        loop_budget.bind_delivery(self.delivery)

    def source_valid(self, source):
        return self.source_error(source) is None

    def source_error(self, source):
        if not isinstance(source, dict) or not isinstance(source.get('source_ref'), str):
            return '出处格式不正确，必须有 source_ref'
        ref, quote, span = source['source_ref'], source.get('quote'), source.get('subrange')
        if (set(source) - {'source_ref', 'quote', 'subrange'} or quote is not None and not isinstance(quote, str)
                or span is not None and (not isinstance(span, dict) or set(span) != {'start', 'end'}
                    or type(span['start']) is not int or type(span['end']) is not int or not 0 <= span['start'] < span['end'])):
            return '出处格式不正确，quote须为文本，subrange须为有效字符起止位置'
        def in_text(text):
            if span is not None:
                if (not isinstance(span, dict) or type(span.get('start')) is not int or type(span.get('end')) is not int
                        or not 0 <= span['start'] < span['end'] <= len(text)):
                    return False
                return _quote_range(text[span['start']:span['end']], quote) is not None
            return _quote_range(text, quote) is not None
        if ref in self.materials:
            text = self.materials[ref]
            if ref != 'run_input':
                text = text[:self.material_sent.get(ref, 0)]
                if not text:
                    return '上传材料尚未实际发送给模型'
            if span is not None and span['end'] > len(text):
                return '引用区间超出本次已读材料'
            if not in_text(text):
                return '引文与本次已交付原文不匹配（仅忽略空白并允许按序省略）'
            start, end = (span['start'], span['end']) if span else (0, len(text))
            self._remember_source(ref, dict(self.material_metadata[ref], source_ref=ref,
                start=start, end=end, excerpt=text[start:end]))
            return None
        ctx = self.dispatch
        if ctx is None:
            return '出处未在本次运行登记'
        registry = getattr(ctx, 'knowledge_receipt_registry', None)
        if registry is not None:
            if registry.run_id != self.run_id:
                return '出处登记属于其他运行，不能跨运行引用'
            window = registry.delivery_windows.get(ref)
            if window is not None and window['source'].get('source_kind') != 'record':
                from app.services.knowledge_source_projection_service import SCOPE_SKILL_KB
                from app.services.patient_record_result_contract import _REFERENCE_CHANNELS
                meta = window['source']
                if (registry.scope != SCOPE_SKILL_KB or meta.get('origin_run_id') != self.run_id
                        or meta.get('source_role') != 'reference' or meta.get('runtime_owner') != 'tool_runtime'
                        or meta.get('channel') not in _REFERENCE_CHANNELS):
                    return '出处的运行、用途或工具通道不受本次运行接受'
                if not window['actually_sent']:
                    return '材料已登记但尚未实际发送给模型'
                if span is None:
                    for a, b in window['sent_ranges']:
                        piece, error = registry.resolve_window(ref, start=a, end=b)
                        if piece is not None and not error and in_text(piece['excerpt']):
                            self._remember_source(ref, piece)
                            return None
                    return '引文与本次已交付原文不匹配（仅忽略空白并允许按序省略）'
                resolved, error = registry.resolve_window(ref,
                    start=span['start'], end=span['end'])
                if error or resolved is None:
                    return '引用区间超出本次实际交付范围'
                if _quote_range(resolved['excerpt'], quote) is None:
                    return '引文与引用区间内的已交付原文不匹配'
                self._remember_source(ref, resolved)
                return None
            from app.services.patient_record_result_contract import _basis_ref
            receipt, error = _basis_ref(registry, self.run_id, dict(source_ref=ref))
            if receipt is not None and not error:
                if not in_text(receipt.get('excerpt') or ''):
                    return '引文或引用区间与本次回执原文不匹配'
                self._remember_source(ref, receipt)
                return None
        record = getattr(ctx, 'decision_record_input', None)
        delivery = getattr(record, 'delivery', None)
        if delivery is not None and delivery.ranges.get(ref):
            from app.services.patient_record_result_contract import _record_ref
            claim = dict(source_ref=ref)
            if span is not None:
                claim['subrange'] = span
            resolved, error = _record_ref(record.conn, self.run_id, claim, model_delivery=delivery)
            if error or resolved is None:
                return '病历出处未通过本次运行的原文核对：' + str(error)
            if span is not None and not delivery.allows(ref, resolved['start'], resolved['end']):
                return '病历引用区间超出本次实际交付范围'
            accepted = False
            for a, b in delivery.ranges[ref]:
                a, b = max(a, resolved['start']), min(b, resolved['end'])
                if a >= b:
                    continue
                text = resolved['excerpt'][a-resolved['start']:b-resolved['start']]
                match = _quote_range(text, quote)
                if match is not None:
                    start, end = match
                    accepted = self._remember_source(ref, dict(resolved, start=a+start,
                        end=a+end, excerpt=text[start:end]))
            return None if accepted else '引文与本次已交付病历区间不匹配'
        if registry is not None and registry.get(ref) is not None:
            return '出处的运行、用途或工具通道不受本次运行接受，或材料尚未实际交付'
        return '出处未在本次运行登记（可能来自其他运行或未交付材料）'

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
            source_errors = []
            if node['source'] == 'user_field' and not host_bound:
                raw = self._binding(node)
                host_bound = True
            if raw is None:
                raw = dict(status='incomplete', sources=[])
                reason = '模型未提交事实' if not self.submitted else '没有提交这项事实'
            try:
                fact = Fact.model_validate(raw).model_dump()
            except (ValueError, TypeError) as exc:
                fact = dict(status='unreadable', value=None, sources=[])
                reason = '提交的事实格式不正确'
                if isinstance(raw, dict) and raw.get('status') not in STATUSES:
                    reason += '：status 仅允许 ' + '、'.join(STATUSES) + '，收到 ' + str(raw.get('status'))
                elif hasattr(exc, 'errors'):
                    reason += '：' + '；'.join('.'.join(map(str, e['loc'])) + ' ' + e['msg'] for e in exc.errors())
            sources = fact['sources'] or list(inherited)
            fact['sources'] = deepcopy(sources)
            if node['evidence'] != 'user_value' and not host_bound:
                # Missing submissions remain incomplete; an explicit absent must
                # also be grounded, otherwise defaults would conceal bad refs.
                source_errors = self._source_errors(sources)
                if source_errors:
                    fact.update(status='unreadable', value=None)
                    reason = self._source_reason(source_errors)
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
                    event_source_errors = self._source_errors(event['sources'])
                    if event_source_errors:
                        event.update(status='unreadable', value=None)
                        event_reason = self._source_reason(event_source_errors)
                    audits.append(dict(input_id=f'{path}[{index}]', reported=reported_event,
                        accepted=deepcopy(event), degradation_reason=event_reason, source_errors=event_source_errors))
                    events.append(event)
                fact['value'] = events
            audits.append(dict(input_id=path, reported=reported, accepted=deepcopy(fact), degradation_reason=reason,
                               source_errors=source_errors))
            return fact
        facts = {n['id']: accept(n, self.submitted.get(n['id']), n['id']) for n in self.rules['inputs']}
        return facts, audits

    def _source_errors(self, sources):
        errors = []
        for source in sources:
            error = self.source_error(source)
            if error:
                errors.append(dict(source_ref=source.get('source_ref') if isinstance(source, dict) else None, reason=error))
        return errors

    @staticmethod
    def _source_reason(errors):
        return '出处未核实：' + '；'.join(str(e['source_ref'] or '未提供编号') + '：' + e['reason'] for e in errors)

    def calculate(self):
        facts, audit = self.facts()
        result = execute(self.rules, facts)
        coverage = self.collection.coverage(facts, audit)
        from app.services.decision_fact_collection import project_input_audit
        audit = project_input_audit(self.rules, audit, coverage)
        if self.needs_submission():
            result['conclusion'] = dict(id='manual', label='待人工判断', reasons=[
                '适用事实尚未核验完成：' + '、'.join(self.collection.pending()) if self.collection.active
                else '模型未提交事实，无法按规则完成判断'])
            result['trace'].append(dict(step='fact_submission_gate', node_id='conclusion',
                result=deepcopy(result['conclusion'])))
        from app.services.decision_result_presentation import confirmed_score_summary
        result['confirmed_summary'] = confirmed_score_summary(self.rules, result)
        record = getattr(self.dispatch, 'decision_record_input', None)
        ranges = getattr(getattr(record, 'delivery', None), 'ranges', {})
        registry = getattr(self.dispatch, 'knowledge_receipt_registry', None)
        from app.services.evidence_floor_service import delivered_sources
        material_delivered = bool(self.materials.get('run_input') or any(self.material_sent.values()) or ranges or (registry is not None and registry.run_id == self.run_id
            and (any(w['actually_sent'] for w in registry.delivery_windows.values()) or
                 not registry.windowed_delivery and delivered_sources(registry))))
        return dict(schema_version='decision_result/v1', **result,
            rules=deepcopy(self.rules), accepted_facts=facts, input_audit=audit, source_catalog=deepcopy(self.source_catalog),
            collection=self.collection.audit(),
            input_signature=input_signature(self.rules), submission_count=self.submission_count,
            version_hash=self.version_hash,
            sources_verified=(not any(a['degradation_reason'] and a['applicability'] != 'not_applicable' for a in audit)
                and self.collection.complete() if self.collection.active else not any(a['degradation_reason'] for a in audit)),
            actual_material=material_delivered)


def attach_decision(result, session):
    from app.services.run_answer_projection import clean_answer_text

    decision = session.calculate()
    obj = result.get('output_object')
    obj = deepcopy(obj) if isinstance(obj, dict) else {}
    prior = obj.get('decision') or {}
    supplement = prior.get('supplementary_output', result.get('output') or '')
    supplement = clean_answer_text(supplement, result.get('trace')) or ''
    decision['supplementary_output'] = supplement
    decision['completed'] = result.get('status', 'success') == 'success' and (
        not session.collection.active or session.collection.complete())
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
