"""Rule-package-only collection, reachability and working-context ownership.

The session remains the fact/source validator. This adapter advances bounded
batches; it never interprets labels or supplies business judgements.
"""
from copy import deepcopy
import json
import re

from app.services.decision_rules.common import references
from app.services.material_blocks.run_budget import estimate_tokens


def applicability(rules, facts):
    """Prune only branches selected by the executor using known guard facts."""
    from app.services.decision_rules import execute
    sections = ('inputs', 'calculations', 'checks', 'manual')
    nodes = {n['id']: n for section in sections for n in rules.get(section, [])}
    if 'conclusion' not in rules:
        return {n['id']: dict(applicable=True) for n in rules['inputs']}
    nodes['conclusion'] = rules['conclusion']
    deps = lambda node: {r.split('.')[0] for r in references(node)}
    structural = {key: deps(node) for key, node in nodes.items()}
    effective = deepcopy(structural)
    trace = execute(rules, facts)['trace']
    selected = []
    def guards_known(key, seen=None):
        seen = set() if seen is None else seen
        if key in seen:
            return False
        if key in facts:
            return facts[key]['status'] == 'value'
        return all(guards_known(k, seen | {key}) for k in structural.get(key, ()))
    for node in rules['calculations']:
        if node['op'] != 'select':
            continue
        selections = [t for t in trace if t['step'] == 'selected' and t.get('node_id') == node['id']
                      and t.get('event_index') is None]
        if len(selections) != 1:
            continue
        row = next((r for r in node['rows'] if r['id'] == selections[0]['row_id']), None)
        if row is None or not all(guards_known(k) for r in node['rows'] for k in deps(r['when'])):
            continue
        rows = node['rows'][:node['rows'].index(row)+1] if node['mode'] == 'first_match' else node['rows']
        effective[node['id']] = set().union(*(deps(r['when']) for r in rows)) | deps(row['value'])
        selected.append(dict(node_id=node['id'], row_id=row['id'], guard_input_ids=sorted(
            set().union(*(deps(r['when']) for r in rows)))))
    consumed = set().union(*structural.values())
    roots = [n['id'] for n in rules['calculations'] if n['id'] not in consumed]
    roots += [n['id'] for section in ('checks', 'manual') for n in rules.get(section, [])] + ['conclusion']
    # An unused declared input is conservatively still collected.
    roots += [n['id'] for n in rules['inputs'] if n['id'] not in consumed]
    active = set()
    def visit(key):
        if key in active:
            return
        active.add(key)
        for dep in effective.get(key, ()):
            visit(dep)
    for key in roots:
        visit(key)
    return {n['id']: dict(applicable=n['id'] in active,
                         **({} if n['id'] in active else dict(reason='unselected_rule_branch', selected_rows=selected)))
            for n in rules['inputs']}


def project_input_audit(rules, audit, coverage):
    """Public result fields; raw collection/validation diagnostics stay in coverage.

    Impact follows all structural references, including unselected branches.
    Labels and model-authored gap prose never decide priority or responsibility.
    """
    inputs = {n['id']: n for n in rules['inputs']}
    nodes = [n for section in ('calculations', 'checks', 'manual') for n in rules.get(section, [])]
    dependents = {}
    for node in nodes + [dict(rules.get('conclusion', {}), id='conclusion')]:
        for ref in references(node):
            dependents.setdefault(ref.split('.')[0], set()).add(node['id'])
    manual_ids = {n['id'] for n in rules.get('manual', [])}
    impacts = {}
    for key in inputs:
        reached, pending = set(), [key]
        while pending:
            for parent in dependents.get(pending.pop(), ()):
                if parent not in reached:
                    reached.add(parent)
                    pending.append(parent)
        chapters = list(dict.fromkeys(n['group'] for n in rules.get('calculations', [])
                                     if n['id'] in reached and n.get('group')))
        if reached & (manual_ids | {'conclusion'}):
            if '综合结论' not in chapters:
                chapters.append('综合结论')
        impacts[key] = dict(priority='safety' if reached & manual_ids else 'normal', affected_chapters=chapters)

    for item in audit:
        path = item['input_id']
        key = path.split('[')[0].split('.')[0]
        node, state = inputs[key], coverage[key]
        # Match executor trace identities used by the result page, while facts()
        # retains its indexed paths for submission validation.
        event = re.search(r'\[(\d+)\]', path)
        if event:
            item['event_index'] = int(event[1])
            item['input_id'] = re.sub(r'\[\d+\]', '', path)
        item.update(deepcopy(impacts[key]))
        item['applicability'] = 'applicable' if state['applicable'] else 'not_applicable'
        item['applicability_reason'] = ('本次规则需要核对该项。' if state['applicable']
                                        else '本次已选用其他规则分支，该项不适用。')
        if not state['applicable'] or item['accepted']['status'] == 'value':
            continue
        label = node['label']
        if '.' in item['input_id']:
            label = next((n['label'] for n in node.get('items', [])
                          if n['id'] == item['input_id'].split('.', 1)[1]), label)
        kind = (state.get('gap') or {}).get('kind')
        if node['source'] == 'user_field':
            category, detail = 'user_input', f'请填写或修正“{label}”。'
        elif state['state'] == 'stalled':
            category, detail = 'execution', f'“{label}”多次查证仍未完成，本次未取得有效结果。'
        elif (item['source_errors'] or item['degradation_reason'] and item['reported'] is not None
              or state['state'] == 'needs_correction'):
            category, detail = 'submission', f'“{label}”的事实格式或引用尚未通过核对。'
        elif state['state'] == 'gap':
            category = dict(material_missing='author_material', author_judgement='author_policy',
                            conflict='author_policy', unreadable='unreadable', needs_user_input='user_input')[kind]
            detail = {
                'material_missing': f'已查阅的资料未提供“{label}”所需的依据。',
                'author_judgement': f'“{label}”的判断标准尚未明确，需作者补充。',
                'conflict': f'“{label}”的现有依据相互矛盾，需作者明确采用口径。',
                'unreadable': f'“{label}”所需的原文无法清楚辨认。',
                'needs_user_input': f'“{label}”要等使用者填好本次输入后才能判断。',
            }[kind]
        elif state['state'] == 'accepted' and item['accepted']['status'] == 'absent':
            category, detail = 'author_material', f'已核对资料，但未找到“{label}”所需的内容。'
        else:
            category, detail = 'execution', f'本次尚未完成“{label}”的查证。'
        # Never expose author IDs, tool instructions or source diagnostics from
        # gap.reason here; the collection audit preserves that original detail.
        item.update(reason_category=category, reason_detail=detail)
    return audit


GAP_SCHEMA = dict(type='object', properties=dict(
    kind=dict(type='string', enum=['material_missing', 'author_judgement', 'unreadable', 'conflict', 'needs_user_input'],
              description='material_missing资料里没有；author_judgement评分标准本身没说清；unreadable原文看不清；'
                          'conflict依据相互矛盾；needs_user_input要等使用者填写的输入（如适应证、给药方案）才能判断。'),
    reason=dict(type='string', minLength=1),
    observation_ids=dict(type='array', items=dict(type='string'), minItems=1)),
    required=['kind', 'reason', 'observation_ids'], additionalProperties=False)


def request_components(messages, tools):
    """Content-free replay diagnostics; independent estimates are not billing."""
    parts = dict(system=[], schema=tools, originals=[], metadata=[], history=[])
    def split(value):
        if isinstance(value, list):
            return [split(v) for v in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, child in value.items():
            if key in ('text', 'content', 'excerpt', 'quote_text', 'snippet', 'parent_context') and isinstance(child, str):
                parts['originals'].append(child)
            else:
                result[key] = split(child)
        return result
    for message in messages:
        if message['role'] == 'tool':
            try:
                parts['metadata'].append(split(json.loads(message.get('content') or '')))
            except (ValueError, TypeError):
                parts['history'].append(message)
        else:
            parts['system' if message['role'] == 'system' else 'history'].append(message)
    return {key: dict(bytes=len(json.dumps(value, ensure_ascii=False).encode()), estimated_tokens=estimate_tokens(value))
            for key, value in parts.items()}


class DecisionFactCollection:
    def __init__(self, session):
        self.session = session
        self.batch_size = 6
        self.current = []
        self.batch_number = 0
        self.stalled = {}
        self.corrections = {}
        self.gaps = {}
        self.attempts = []
        self.observations = {}
        self.sent_observations = set()
        self.archived_messages = []
        self.no_progress = 0
        self.submit_only_round = 0
        self.submit_only_pending = False
        self.submit_only_attempted = False
        self.submit_only_revision = 0
        self.revision = 0
        self.round_revision = 0
        self.boundary = None
        self.summary_index = None
        self.budget = None
        self.active = False
        self.steps = []
        self.last_action = '尚未提交当前批事实'
        self.request_room = None
        self.checkpoint_ids = set()

    def coverage(self, facts=None, audit=None):
        if facts is None:
            facts, audit = self.session.facts()
        applicable = applicability(self.session.rules, facts)
        errors = {a['input_id'].split('[')[0].split('.')[0] for a in audit if a['degradation_reason']}
        result = {}
        for node in self.session.rules['inputs']:
            key = node['id']
            state, reason = 'pending', '尚未查明并提交'
            if not applicable[key]['applicable']:
                state, reason = 'not_applicable', applicable[key]['reason']
            elif node['source'] == 'user_field':
                state = 'accepted' if facts[key]['status'] == 'value' and key not in errors else 'user_missing'
                reason = None if state == 'accepted' else '使用者未填写有效输入'
            elif key in self.corrections or key in errors and key in self.session.submitted:
                state, reason = 'needs_correction', self.corrections.get(key, '提交格式或来源未通过核验')
            elif key in self.session.submitted and key not in errors and facts[key]['status'] in ('value', 'absent'):
                state, reason = 'accepted', None
            elif key in self.gaps and key not in errors:
                state, reason = 'gap', self.gaps[key]['reason']
            if key in self.stalled and state in ('pending', 'needs_correction'):
                state, reason = 'stalled', self.stalled[key]
            result[key] = dict(applicable[key], state=state, reason=reason,
                               **(dict(gap=deepcopy(self.gaps[key])) if state == 'gap' else {}))
        return result

    def pending(self):
        return [k for k, v in self.coverage().items() if v['state'] in ('pending', 'needs_correction', 'stalled')]

    def complete(self):
        return not self.pending()

    def gap_error(self, gap):
        if (not isinstance(gap, dict) or set(gap) != {'kind', 'reason', 'observation_ids'}
                or gap.get('kind') not in GAP_SCHEMA['properties']['kind']['enum']
                or not isinstance(gap.get('reason'), str) or not gap['reason'].strip()
                or not isinstance(gap.get('observation_ids'), list) or not gap['observation_ids']
                or any(not isinstance(i, str) or i not in self.sent_observations for i in gap['observation_ids'])):
            return '缺口须写明 kind、具体 reason 和本次已实际交付的查阅 observation_ids；未查完不能冒充真实缺口'
        last = self.observations[gap['observation_ids'][-1]].get('sent_payload', {})
        if (last.get('ok') is not True or last.get('continuation') or last.get('truncated')
                or last.get('decision_reading_notice') or (last.get('reading_progress') or {}).get('complete') is False):
            return '查阅失败或仍有未交付范围，不能据此确认资料缺失或判断缺口；请继续查阅'
        return None

    def bind(self, budget, steps):
        self.active = True
        self.budget, self.steps = budget, steps
        self.observe_delivery(budget)
        # Do not run the generic length-triggered original-text compactor on
        # unverified batches. Only our verified checkpoint may release them.
        budget.message_compactor = self.compact_history

    def observe_delivery(self, budget):
        """Track actual sends even when this session does not use batching."""
        observer = budget.input_observer
        def sent(messages):
            if observer is not None:
                observer(messages)
            for message in messages:
                if message.get('role') != 'tool':
                    continue
                try:
                    payload = json.loads(message.get('content') or '')
                except (ValueError, TypeError):
                    continue
                if isinstance(payload, dict) and payload.get('decision_observation_id') in self.observations:
                    self.sent_observations.add(payload['decision_observation_id'])
                    self.observations[payload['decision_observation_id']]['sent_payload'] = deepcopy(payload)
                if isinstance(payload, dict) and payload.get('decision_source_ref') in self.session.materials:
                    ref = payload['decision_source_ref']
                    text = payload.get('content')
                    if isinstance(text, str) and text and self.session.materials[ref].startswith(text):
                        self.session.material_sent[ref] = max(self.session.material_sent.get(ref, 0), len(text))
        budget.input_observer = sent

    def next_observation_id(self):
        return f'decision_read_{len(self.observations)+1}'

    def project(self, name, payload):
        if not name.startswith(('read_', 'search_', 'patient_record_')):
            return payload
        # Keep the complete tool return on the host, including empty/error reads.
        ident = self.next_observation_id()
        self.observations[ident] = dict(tool=name, payload=deepcopy(payload))
        self.last_action = name + ('：' + str(payload.get('error')) if not payload.get('ok') else '：尚未核验新事实')
        seen = set()
        def reduce(value):
            if isinstance(value, list):
                return [reduce(v) for v in value]
            if not isinstance(value, dict):
                return value
            result = {k: reduce(v) for k, v in value.items() if k not in (
                'receipt_seal', 'receipt_seal_version', 'evidence_text_hash', 'content_hash')}
            source = value.get('source') if isinstance(value.get('source'), dict) else value
            ref = source.get('source_ref') or value.get('decision_source_ref')
            field = next((k for k in ('text', 'content', 'excerpt') if isinstance(value.get(k), str)), None)
            if ref and field:
                window = (ref, source.get('start', value.get('delivered_start', 0)), value[field])
                if window in seen:
                    for key in ('text', 'content', 'excerpt', 'snippet', 'quote_text', 'parent_context'):
                        result.pop(key, None)
                    result['same_delivery_window'] = True
                else:
                    seen.add(window)
            return result
        record = getattr(self.session.dispatch, 'decision_record_input', None)
        projected = deepcopy(payload) if record is not None else reduce(payload)
        projected['decision_observation_id'] = ident
        # Bound new reading output before it can crowd out submission. Prefixes
        # stay literal; omitted tails never acquire actual-send authorization.
        if record is None and self.request_room is not None:
            limit, count = 4000, 128
            def bounded(value, key=''):
                if isinstance(value, dict):
                    return {k: bounded(v, k) for k, v in value.items()}
                if isinstance(value, list):
                    return [bounded(v) for v in (value[:count] if key in ('results', 'items', 'fragments', 'groups') else value)]
                if isinstance(value, str) and key in ('text', 'content', 'excerpt', 'snippet', 'parent_context', 'quote_text'):
                    return value[:limit]
                return value
            original = projected
            while estimate_tokens(projected) > self.request_room and (limit or count > 1):
                limit, count = limit//2, max(1, count//2)
                candidate = bounded(original)
                candidate.pop('continuation', None)
                candidate['decision_reading_notice'] = '仅交付所示原文前缀/片段；其余未读。按原定位缩小max_chars或章节范围重读，不能跳到原回执末尾。'
                if estimate_tokens(candidate) < estimate_tokens(projected):
                    projected = candidate
            if estimate_tokens(projected) > self.request_room:
                fallback = dict(ok=payload.get('ok'), decision_observation_id=ident,
                    decision_reading_notice='请求空间不足，原文尚未交付；先提交已有事实，再按原定位缩小范围重读。')
                if estimate_tokens(fallback) < estimate_tokens(projected):
                    projected = fallback
            if projected is not original:
                from app.services.runtime_limit_visibility import safe_payload_window_hits as payload_window_hits
                entries = payload_window_hits(original, projected, key='decision.model_visible',
                    scope=dict(observation_id=ident))
                if entries:
                    self.steps.append(dict(tool='decision_reading_window', limit_hits=entries))
            self.request_room = max(0, self.request_room - estimate_tokens(projected) - 64)
        return projected

    def _summary(self):
        facts, audit = self.session.facts()
        coverage = self.coverage(facts, audit)
        return dict(instruction='旧批已保存；原文由宿主保留，需要复核请重新读取。只处理当前批，逐项提交后按错误更正。',
            saved_facts={k: f for k, f in facts.items() if coverage[k]['state'] in ('accepted', 'gap')},
            source_locations={ref: [{k: s[k] for k in ('document_name', 'document_id', 'page_no', 'chunk_id',
                'source_chunk_id', 'section_path', 'start', 'end') if k in s} for s in sources]
                for ref, sources in self.session.source_catalog.items()},
            coverage=coverage, current_batch=self.current, batch_number=self.batch_number)

    def _release(self, messages):
        coverage = self.coverage()
        if any(coverage[k]['state'] not in ('accepted', 'gap', 'not_applicable') for k in self.checkpoint_ids):
            return
        if self.boundary is None or len(messages) <= self.boundary:
            return
        self.archived_messages.extend(deepcopy(messages[self.boundary:]))
        del messages[self.boundary:]
        self.checkpoint_ids.clear()
        self.steps.append(dict(step='decision_batch_context_released', batch_number=self.batch_number,
                               archived_message_count=len(self.archived_messages)))

    def compact_history(self, messages, tools, kwargs, force=False):
        # Called by the shared finalizer too; never throw away an unresolved batch.
        coverage = self.coverage()
        if self.current and all(coverage[k]['state'] in ('accepted', 'gap', 'not_applicable') for k in self.current):
            self._release(messages)

    def prepare(self, messages, tools, kwargs):
        """Project this batch's schema and enforce <80% S before every request."""
        submission_notice = False
        if self.submit_only_pending:
            # Judge a whole model response, after every tool receipt is present.
            # Parallel rejected calls are not the model's correction opportunity.
            self.submit_only_pending = False
            if self.revision != self.submit_only_revision:
                self.submit_only_round = 0
                self.no_progress = 0
            elif self.submit_only_attempted and self.submit_only_round == 1:
                self.submit_only_round = 2
                submission_notice = True
            else:
                coverage = self.coverage()
                stalled = {}
                for key in self.current:
                    if coverage[key]['state'] in ('pending', 'needs_correction'):
                        stalled[key] = dict(code='three_actions_without_fact_progress',
                            detail=coverage[key]['reason'], last_action=self.last_action,
                            submission_rounds=self.submit_only_round)
                self.stalled.update(stalled)
                if stalled:
                    self.steps.append(dict(step='decision_batch_stalled', batch_number=self.batch_number,
                                           facts=deepcopy(stalled)))
                self.submit_only_round = 0
        coverage = self.coverage()
        if self.boundary is None:
            self.summary_index = len(messages)
            messages.append(dict(role='system', content=''))
            self.boundary = len(messages)
        if self.current and all(coverage[k]['state'] in ('accepted', 'gap', 'not_applicable', 'stalled') for k in self.current):
            # A stalled batch remains in audit and is not a verified checkpoint.
            if not any(coverage[k]['state'] == 'stalled' for k in self.current):
                self._release(messages)
            self.current = []
        instruction_index = None
        if not self.current:
            self.current = [k for k, v in coverage.items() if v['state'] in ('pending', 'needs_correction')][:self.batch_size]
            if self.current:
                self.batch_number += 1
                self.no_progress = 0
                self.submit_only_round = 0
                instruction_index = len(messages)
                messages.append(dict(role='user', content=''))
        if self.current and self.no_progress >= 3 and not self.submit_only_round:
            self.submit_only_round = 1
            submission_notice = True
        submission_index = None
        if submission_notice:
            submission_index = len(messages)
            messages.append(dict(role='user', content=''))
        if self.submit_only_round:
            self.submit_only_revision = self.revision
            self.submit_only_attempted = False
        self.round_revision = self.revision
        while True:
            messages[self.summary_index]['content'] = json.dumps(self._summary(), ensure_ascii=False)
            schema = self.session.schema(self.current)
            if instruction_index is not None:
                nodes = {n['id']: n for n in self.session.rules['inputs']}
                def brief(node):
                    text = node['instruction']
                    if len(text) <= 240:
                        return text
                    end = max(text.rfind(mark, 0, 240) + 1 for mark in ('。', '\n'))
                    return text[:end or 240] + '…（完整采集说明见本项工具字段）'
                messages[instruction_index]['content'] = (
                    f'[宿主事实采集第{self.batch_number}批] '
                    + ('上一批已结束，不再查上一批的话题。' if self.batch_number > 1 else '现在开始首批事实采集。')
                    + '现在只查本批事实（编号 | 名称 | 采集说明）：\n'
                    + '\n'.join(f"{key} | {nodes[key]['label']} | {brief(nodes[key])}" for key in self.current)
                    + '\n查完本批即调用 submit_decision_inputs，按提交工具字段填写。'
                    '这条消息是宿主指令，不是原文证据。')
            if submission_index is not None:
                messages[submission_index]['content'] = (
                    '[宿主本批只提交] ' + ('上次提交未取得有效事实进展，请按工具回执改正一次。' if self.submit_only_round == 2
                                        else '本批已连续三次动作无事实进展，现在停止读取。')
                    + '只能调用 submit_decision_inputs，逐项提交本批：' + '、'.join(self.current) + '。'
                    '按已读内容，有依据用 value 并附 sources；确认没有用 absent；没查完用 incomplete 并给 gap。'
                    'gap 的 kind/reason/observation_ids 沿用现有规则，只能引用已实际交付的查阅，不得编造来源或缺口。'
                    '这条消息是宿主指令，不是原文证据。')
            projected = ([schema] if self.submit_only_round else
                         [schema if s['function']['name'] == 'submit_decision_inputs' else s for s in tools])
            size = self.budget.estimate_tokens(self.budget.payload(messages, projected, kwargs))
            if size < self.budget.max_input * .8:
                self.request_room = max(256, int(self.budget.max_input * .8) - size - 1024)
                self.checkpoint_ids.update(self.current)
                self.steps.append(dict(step='decision_batch_request', batch_number=self.batch_number,
                    input_ids=list(self.current), input_tokens=size, max_input=self.budget.max_input,
                    components=request_components(messages, projected)))
                if submission_notice:
                    self.steps.append(dict(step='decision_batch_submit_only', batch_number=self.batch_number,
                                           input_ids=list(self.current), submission_round=self.submit_only_round))
                return projected, None
            if len(self.current) > 1:
                self.batch_size = max(1, len(self.current)//2)
                self.current = self.current[:self.batch_size]
                if instruction_index is None:
                    instruction_index = len(messages)
                    messages.append(dict(role='user', content=''))
                continue
            # Retain unresolved original history. A small submit-only request is
            # preferable to filling S; if even that cannot fit, stop honestly.
            projected = [schema]
            size = self.budget.estimate_tokens(self.budget.payload(messages, projected, kwargs))
            if size < self.budget.max_input * .8:
                self.checkpoint_ids.update(self.current)
                return projected, None
            return projected, 'decision_batch_input_cap'

    def after_action(self, tool_name=None):
        if self.submit_only_round:
            self.submit_only_pending = True
            self.submit_only_attempted |= tool_name == 'submit_decision_inputs'
            return
        self.no_progress = 0 if self.revision != self.round_revision else self.no_progress + 1
        self.round_revision = self.revision

    def audit(self):
        return dict(schema_version='decision_collection/v1', coverage=self.coverage(),
                    batches=self.batch_number, submissions=deepcopy(self.attempts))
