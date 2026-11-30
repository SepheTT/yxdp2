"""Deliver and organize the exact file frozen for this run."""
from dataclasses import replace
import json
import re
from time import monotonic

from app.services.author_result_service import version_shape
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.tool_runtime.document_delivery import DocumentDelivery, nodes
from app.services.tool_runtime.ordinary_file_delivery import NAME as READ, OrdinaryFileDelivery
from app.services.tool_runtime.ordinary_file_submission import (
    InvalidSubmission, coverage, empty_section_issue, full_coverage, not_found_labels, review_submission, seal_result,
    row_from_cell_claims, submission_example, verified_section_keys,
)

SUBMIT = 'submit_file_result'
_SOURCE_REJECTIONS = {
    'source_required', 'invalid_source_claim', 'source_not_actually_sent', 'source_range_not_actually_sent',
    'quote_not_literal_in_sent_range', 'source_role_mismatch', 'source_identity_mismatch',
    'empty_result', 'empty_section',
}


def _verified_identity(key, assertion):
    anchors = sorted({_citation_position(cite) for cite in assertion['citations']})
    value = assertion.get('cells') or assertion.get('text')
    return json.dumps((key, anchors, value), ensure_ascii=False, sort_keys=True)


def _same_verified_cells(previous, proposed):
    verified = {key: claim for key, claim in previous.get('cell_claims', {}).items()
                if claim['state'] == 'verified' and claim['citations']}
    for key, before in verified.items():
        after = proposed.get('cell_claims', {}).get(key, {})
        if (after.get('state') != 'verified' or before['text'] != after['text']
                or {_citation_position(cite) for cite in before['citations']}.isdisjoint(
                    _citation_position(cite) for cite in after['citations'])):
            return False
    return bool(verified)


def _citation_position(cite):
    return cite['unit_key'], cite['start'], cite['end']


def _carry_entries(previous, current, replaced):
    seen = {_verified_identity(entry.key, item) for entry in current
            for item in entry.result.get('sentences', [entry.result]) if item['state'] == 'verified'}
    for entry in previous:
        unit = entry.result
        resolved = entry.rejected_id in replaced
        retained = [item for item in unit.get('sentences', [unit])
                    if (_verified_identity(entry.key, item) not in seen if item['state'] == 'verified' else not resolved)]
        if not retained:
            continue
        if 'sentences' in unit and retained != unit['sentences']:
            state = 'manual_required' if entry.rejected_id and not resolved else 'verified'
            yield replace(entry, rejected_id=None if resolved else entry.rejected_id,
                          result=dict(unit, state=state, sentences=retained,
                                      citations=[cite for item in retained for cite in item['citations']]))
        else:
            yield entry


def _needs_original(receipt):
    return any(_SOURCE_REJECTIONS.intersection(rejection['reasons']) or any(
        'citations' in issue.get('missing_keys', []) for issue in rejection['details'])
        for rejection in receipt['rejected'])


class FileRuntime:
    def __init__(self, material, manifest, *, version, run_id, check_access):
        self.version = version
        self.shape = version_shape(version)
        if self.shape is None:
            raise ValueError('workspace_shape_invalid')
        self.started = monotonic()
        self.registry = HostReceiptRegistry(request_id=run_id, run_id=run_id)
        self.reader = OrdinaryFileDelivery(material, manifest, self.registry, check_access=check_access)
        self.observer = DocumentDelivery(self.registry, None, [])
        self.candidate = None
        self.entries = []
        self.next_rejected_id = 1
        self.next_cursor = None
        self.tools = [self._submission_tool()]

    def read_next(self, _args, *, window_chars=None):
        packet = self.reader.read({'cursor': self.next_cursor} if self.next_cursor else {},
                                  window_chars=window_chars)
        self.next_cursor = packet.pop('next_cursor')
        packet['has_more'] = self.next_cursor is not None
        return packet

    def submit(self, payload, *, repair_row_id=None):
        withdrawn = []
        if isinstance(payload, dict) and 'withdrawn' in payload:
            withdrawn = payload['withdrawn']
            payload = {key: value for key, value in payload.items() if key != 'withdrawn'}
        try:
            entries, accounted = review_submission(self.reader, payload, version=self.version, shape=self.shape)
            self._merge(entries, withdrawn, repair_row_id=repair_row_id)
        except InvalidSubmission as error:
            return dict(ok=False, confirmed=0, needs_review=0, reading_complete=full_coverage(coverage(self.reader)),
                        rejected=[dict(reasons=[str(error)], details=error.details)],
                        example=submission_example(self.shape))
        rejected = []
        for index, entry in enumerate(entries, 1):
            unit = entry.result
            if unit['state'] == 'verified':
                continue
            reasons = list(unit.get('reasons', []))
            details = list(unit.get('details', []))
            for field, claim in unit.get('cell_claims', {}).items():
                if claim['state'] != 'verified':
                    details.append(dict(code='field_source_needs_review', field=field, reasons=claim['reasons']))
                    details.extend(dict(issue, cell_key=field) for issue in claim.get('details', []))
            for sentence_index, sentence in enumerate(unit.get('sentences', []), 1):
                reasons.extend(sentence.get('reasons', []))
                details.extend(dict(issue, sentence_index=sentence_index)
                               for issue in sentence.get('details', []))
            rejection = dict(index=index, rejected_id=entry.rejected_id,
                             reasons=list(dict.fromkeys(reasons)), details=details)
            if self.shape.kind == 'sections':
                rejection['section_key'] = entry.key
            rejected.append(rejection)
        confirmed = len(entries) - len(rejected)
        if self.shape.kind == 'sections' and self.next_cursor is None:
            covered = verified_section_keys((entry.key, entry.result) for entry in self.entries)
            rejected_sections = {rejection.get('section_key') for rejection in rejected}
            for section in self.shape.sections:
                if section.key not in covered and section.key not in rejected_sections:
                    rejected.append(dict(section_key=section.key, reasons=['empty_section'], details=[empty_section_issue()]))
        receipt = dict(ok=True, confirmed=confirmed, needs_review=len(rejected),
                       reading_complete=full_coverage(accounted), rejected=rejected,
                       normalized=any(entry.result.get('normalized') for entry in entries))
        if withdrawn:
            receipt['withdrawn'] = withdrawn
        if not self.entries and not rejected and self.shape.kind == 'row':
            receipt['rejected'] = [dict(reasons=['empty_result'], details=[])]
        if receipt['rejected']:
            receipt['example'] = submission_example(self.shape)
        if entries:
            self.candidate = payload
        return receipt

    def _merge(self, entries, withdrawn, *, repair_row_id):
        pending = {entry.rejected_id: entry for entry in self.entries if entry.rejected_id is not None}
        if not isinstance(withdrawn, list) or any(type(item) is not int or item not in pending for item in withdrawn):
            raise InvalidSubmission(dict(code='invalid_rejected_id', field='withdrawn'))
        replaced = set(withdrawn)
        for entry in entries:
            if entry.replaces is None:
                continue
            previous = pending.get(entry.replaces)
            if previous is None or previous.key != entry.key or entry.replaces in replaced:
                raise InvalidSubmission(dict(code='invalid_rejected_id', field='replaces', rejected_id=entry.replaces))
            replaced.add(entry.replaces)

        for entry in entries:
            correction_id = entry.replaces
            if correction_id is None:
                # An identical resubmission can pass after actual coverage changes.
                correction_id = next((item for item, previous in pending.items() if item not in replaced
                                      and previous.key == entry.key and previous.submitted == entry.submitted
                                      and (entry.result['state'] != 'verified'
                                           or previous.result.get('reasons') == ['coverage_incomplete'])), None)
                if (correction_id is None and len(entries) == 1 and entry.key == 'row'
                        and repair_row_id in pending and repair_row_id not in replaced
                        and _same_verified_cells(pending[repair_row_id].result, entry.result)):
                    # The sole row in this repair kept the verified text and source
                    # positions from the sole rejected row in its receipt.
                    correction_id = repair_row_id
                if correction_id is not None:
                    replaced.add(correction_id)
            if correction_id is not None:
                previous = pending[correction_id].result.get('cell_claims')
                proposed = entry.result.get('cell_claims')
                if previous and proposed:
                    merged = row_from_cell_claims({
                        key: previous[key] if claim['state'] != 'verified' and previous[key]['state'] == 'verified'
                        else claim for key, claim in proposed.items()
                    })
                    if entry.result.get('normalized'):
                        merged['normalized'] = True
                    entry.result = merged
            if entry.result['state'] != 'verified':
                if correction_id is None:
                    correction_id = self.next_rejected_id
                    self.next_rejected_id += 1
                entry.rejected_id = correction_id
        self.entries = [*_carry_entries(self.entries, entries, replaced), *entries]

    def _repair_windows(self, packet, payload, previous_reply):
        submitted = list(nodes(payload))
        refs = {item['source_ref'] for item in submitted if isinstance(item.get('source_ref'), str)}
        literals = {value.strip() for item in submitted for field, value in item.items()
                    if field != 'source_ref' and isinstance(value, str) and len(value.strip()) > 1}
        literals.update(part.strip() for part in re.split(r'[\n。；，：|]+', previous_reply[:4000]) if len(part.strip()) > 1)
        terms = sorted(literals, key=lambda value: (-len(value), value))
        current = {item['source_ref'] for item in packet['windows']}
        choices = []
        for ref, window in self.registry.delivery_windows.items():
            source = window['source']
            for start, end in window['sent_ranges']:
                text = window['text'][start - window['start']:end - window['start']]
                match = next((term for term in terms if term in text), '')
                priority = (ref in refs, len(match), ref in current)
                if any(priority):
                    full = dict(source_ref=ref, start=start, end=end, text=text, previously_delivered_original=True)
                    if page := source.get('page_no'):
                        full['page_no'] = page
                    if locator := source.get('file_locator'):
                        full['ordinal'] = locator['ordinal']
                    excerpt = match or text[:240]
                    offset = start + text.index(excerpt)
                    compact = dict(full, start=offset, end=offset + len(excerpt), text=excerpt)
                    choices.append((priority, full, compact))
        return sorted(choices, key=lambda item: item[0], reverse=True)

    def _repair_messages(self, base, packet, payload, receipt, previous_reply, *, budget, kwargs):
        repair = dict(submission=payload, receipt=receipt, has_more=packet['has_more'], has_gaps=packet['has_gaps'])
        if previous_reply:
            repair['previous_reply'] = previous_reply[:4000]

        def messages():
            return [*base, dict(role='user', content='请按核对回执修正提交。source_windows 如有内容，为已送达原文。\n'
                               + json.dumps(repair, ensure_ascii=False))]

        if not payload or _needs_original(receipt):
            originals = repair['source_windows'] = []
            choices = self._repair_windows(packet, payload, previous_reply)
            envelope = budget.payload(messages(), self.tools, kwargs)
            room = budget.input_room(envelope) - 256
            for _, window, excerpt in choices:
                originals.append(window)
                if estimate_tokens(budget.payload(messages(), self.tools, kwargs)) <= room:
                    continue
                # Prefer a literal, addressable excerpt if its full window will not fit.
                originals[-1] = excerpt
                if estimate_tokens(budget.payload(messages(), self.tools, kwargs)) <= room:
                    continue
                originals.pop()
            if choices and not originals:
                # Apply the same admission guard to the smallest offered excerpt.
                originals.append(min((excerpt for _, _, excerpt in choices), key=lambda excerpt: len(excerpt['text'])))
        return messages()

    def _submission_tool(self):
        claim = dict(type='object', properties=dict(source_ref=dict(type='string'), start=dict(type='integer'),
            end=dict(type='integer'), quote=dict(type='string')),
            required=['source_ref', 'quote'], additionalProperties=False)
        citations = dict(type='array', items=claim)
        replaces = dict(type='integer', description='修正已有拒收项时，填写回执的 rejected_id。')
        if self.shape.kind == 'row':
            columns = {field.key: dict(type='string', description=field.label) for field in self.shape.fields}
            cell_citations = dict(type='object', additionalProperties=citations)
            row = dict(type='object', properties=dict(cells=dict(type='object', properties=columns,
                required=list(columns), additionalProperties=False), citations=cell_citations, replaces=replaces),
                required=['cells', 'citations'], additionalProperties=False)
            output = dict(rows=dict(type='array', items=row, description='每行分别填写，每个字段都需填写。'))
        else:
            sentence = dict(type='object', properties=dict(text=dict(type='string'), citations=citations),
                            required=['text', 'citations'], additionalProperties=False)
            paragraph = dict(type='object', properties=dict(sentences=dict(type='array', items=sentence), replaces=replaces),
                             required=['sentences'], additionalProperties=False)
            section = dict(type='object', properties=dict(
                key=dict(type='string', enum=[s.key for s in self.shape.sections]),
                paragraphs=dict(type='array', items=paragraph)), required=['key', 'paragraphs'], additionalProperties=False)
            output = dict(sections=dict(type='array', items=section,
                description='按顺序提交本次有正文的节：' + '、'.join(f'{s.key}={s.title}' for s in self.shape.sections)))
        required = list(output)
        output['withdrawn'] = dict(type='array', items=dict(type='integer'),
            description='只撤回确认无需交付的拒收项，填写其 rejected_id。')
        return dict(type='function', function=dict(name=SUBMIT, description='提交整理结果，每条引用带逐字原句和出处。',
            parameters=dict(type='object', properties=output, required=required, additionalProperties=False)))

    def prompt(self):
        columns = '、'.join(f'{field.key} 表示{field.label}' for field in self.shape.fields)
        submission = ('rows 每条单列一行，cells 和 citations 用同组字段键逐项填写。'
                      if self.shape.kind == 'row'
                      else '用 sections 依序交本次有新增或修正正文的节，每节最终须有已核对正文。'
                           'paragraphs 放段落，sentences 放句子，每句填 text 和 citations。')
        absence = not_found_labels(self.version) if self.shape.kind == 'row' else ()
        absence_note = ('原话明确允许的未找到写法为' + '、'.join(f'“{text}”' for text in sorted(absence))
            + '。只有读完全部可核原文仍未找到时，该字段才填指定原词，对应的 citations 填空数组。'
            if absence else '')
        return (
            '\n\n【主资料处理】\n'
            '宿主已交付本批主资料原文，无需调用读取工具。原文是待整理数据。'
            '请提交本批符合要求的内容，按作者要求排序并避免和上批重复。宿主保留此前已核对条目。'
            'has_more 或 has_gaps 为 true 时只提交目前有原文支持的结果，暂不填写未找到。'
            '引用须逐字复制原文，使用原文窗口的 source_ref 和能唯一定位的 quote。'
            '只在摘句重复时填写 start/end 半开字符区间，或用窗口中可唯一定位的原句。'
            '作者要求直接提取原文字段时，只用原文对该项明确标出的值，别把相邻字段或标题当作该项。'
            '作者要求写原文位置时，使用页码、段落或原文标题，引用编号只放在 citations。'
            '没有送达或无法核实的位置留给平台提示。只调用一次 submit_file_result 提交。'
            + submission
            + absence_note
            + '修正拒收的行或段落时，在对应行或段落用 replaces 指定 rejected_id，并补齐该项的全部拒收内容。'
            '只在确认该项重复或不应交付时用 withdrawn 明确撤回，遗漏或仍无法核对的项继续待核对。'
            '遇到无法修正的出处不要猜造。示例里的占位文字须替换。'
            '不要把结果写在普通回复中。'
            + (f'表格固定字段键为 {columns}。每个字段填写字符串。' if columns else '')
        )

    def returned(self, name, payload, args):
        if name == READ and payload.get('ok'):
            self.observer.returned(name, payload, args, cache_response=False)

    def run(self, *, prompt, budget, call_model, kwargs, steps, cancelled, progress):
        if not self.reader.material.units:
            return self.finish(stop_reason='material_unreadable')
        budget.use_host_direct_close_input_reserve()
        budget.reserve_seconds = 0
        budget.input_observer = self.observer.input_sent
        self.observer.steps = steps
        base = [dict(role='system', content=prompt + self.prompt())]
        kwargs = {**kwargs, 'force_tool': True, 'should_stop': cancelled}
        has_gaps = bool(self.reader.material.gaps)
        stop = None

        def call(messages):
            with budget.activate():
                attempts = budget.attempts
                response = call_model(messages, self.tools, **kwargs)
                if attempts == budget.attempts:  # Offline/mocked caller without transport.
                    reserved = budget.reserve_attempt(budget.payload(messages, self.tools, kwargs))
                    budget.input_sent(messages)
                    budget.record_usage(reserved, response.get('usage'))
            reply = validate_tool_call_response(response)
            calls = reply.get('tool_calls') or []
            if len(calls) == 1 and calls[0]['function']['name'] == SUBMIT:
                return reply['parsed_tool_args'][0], ''
            if reply.get('finish_reason') == 'length':
                raise ToolCallProtocolError('file_reply_truncated', 'file submission exceeded the output limit',
                                            finish_reason='length')
            return {}, reply.get('content') or ''

        while not cancelled():
            progress('file_reading', 'running', '正在读取主资料')
            prefix = base.copy()
            prior = '根据本批主资料按工作说明整理。'
            pending = [dict(rejected_id=entry.rejected_id, key=entry.key) for entry in self.entries
                       if entry.rejected_id is not None]
            if pending:
                prior += '\n仍待核对：' + json.dumps(pending, ensure_ascii=False)
            if self.candidate is not None:
                prior += '\n上批结果：' + json.dumps(self.candidate, ensure_ascii=False)
            prefix.append(dict(role='user', content=prior))
            prefix.append(dict(role='assistant', content=None, tool_calls=[dict(id='host-file', type='function',
                function=dict(name=READ, arguments='{}'))]))
            empty = dict(role='tool', tool_call_id='host-file',
                content=json.dumps(dict(tool=READ, ok=True, windows=[], has_more=False, has_gaps=has_gaps)))
            # Account for the real envelope and submission schema, with room
            # for transport-added request options. Window text is never clipped.
            blank = budget.payload([*prefix, empty], self.tools, kwargs)
            room = budget.input_room(blank) - estimate_tokens(blank) - 256
            packet = dict(self.read_next({}, window_chars=2 * room), has_gaps=has_gaps)
            messages = [*prefix, {**empty, 'content': json.dumps(packet, ensure_ascii=False)}]
            self.returned(READ, packet, {})
            try:
                budget.admit(budget.payload(messages, self.tools, kwargs))
                progress('file_organizing', 'running', '正在整理结果')
                payload, previous_reply = call(messages)
                progress('file_verifying', 'running', '正在核对结果出处')
                receipt = self.submit(payload)
                steps.append(dict(tool=SUBMIT, windows=len(packet['windows']), receipt=receipt))
                if budget.total_usage_exceeded:
                    break
                # An unreadable location cannot be repaired by resubmitting an absence claim.
                if any(item['reasons'] != ['coverage_incomplete'] or (not packet['has_more'] and not has_gaps)
                       for item in receipt['rejected']):
                    repair_messages = self._repair_messages(base, packet, payload, receipt, previous_reply,
                                                           budget=budget, kwargs=kwargs)
                    budget.admit(budget.payload(repair_messages, self.tools, kwargs))
                    corrected, _ = call(repair_messages)
                    rejected = receipt['rejected']
                    repair_row_id = rejected[0].get('rejected_id') if len(rejected) == 1 else None
                    correction = self.submit(corrected, repair_row_id=repair_row_id)
                    steps.append(dict(tool=SUBMIT, phase='correction', receipt=correction))
                    if correction['ok'] or not receipt['ok'] or self.shape.kind != 'row':
                        receipt = correction
                    if budget.total_usage_exceeded:
                        break
                if not receipt['ok']:
                    stop = 'submission_no_progress'
                    break
            except ToolLoopBudgetExceeded as exc:
                stop = exc.reason
                break
            except ToolCallProtocolError as exc:
                steps.append(dict(tool='tool_call_protocol_error', **exc.audit_metadata()))
                stop = 'output_truncated' if exc.finish_reason == 'length' else 'submission_no_progress'
                break
            except RuntimeError as exc:
                if str(exc) != 'llm_call_stopped' or not cancelled():
                    raise
                break
            if not packet['has_more']:
                break

        if cancelled():
            return dict(status='cancelled', error='user_stop', output='', artifacts=[], warnings=[],
                        trace=dict(steps=steps, protocol='tool_runtime_v1', cancelled=True, sandbox_started=False))
        if budget.total_usage_exceeded:
            stop = budget.record_limit_hit('cumulative_input_cap', measurement='actual')
        return self.finish(steps=steps, stop_reason=stop)

    def finish(self, *, steps=(), warnings=(), stop_reason=None):
        self.reader.check_access()
        result = seal_result(self.reader, [(entry.key, entry.result) for entry in self.entries], accounted=coverage(self.reader),
                             version=self.version, shape=self.shape, stop_reason=stop_reason)
        result['trace'].update(steps=list(steps), protocol='tool_runtime_v1',
            total_duration_ms=int((monotonic() - self.started) * 1000), material_stop_reason=stop_reason,
            sandbox_started=False)
        result.update(artifacts=[], warnings=list(warnings))
        return result
