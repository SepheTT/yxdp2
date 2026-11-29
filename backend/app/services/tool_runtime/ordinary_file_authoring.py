"""Deliver and organize the exact file frozen for this run."""
import json
from time import monotonic

from app.services.author_result_service import version_shape
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.ordinary_file_delivery import NAME as READ, OrdinaryFileDelivery
from app.services.tool_runtime.ordinary_file_submission import (
    InvalidSubmission, coverage, full_coverage, not_found_labels, submission_example, submit,
)

SUBMIT = 'submit_file_result'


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
        self.confirmed = 0
        self.next_cursor = None
        self.tools = [self._submission_tool()]

    def read_next(self, _args, *, window_chars=None):
        packet = self.reader.read({'cursor': self.next_cursor} if self.next_cursor else {},
                                  window_chars=window_chars)
        self.next_cursor = packet.pop('next_cursor')
        packet['has_more'] = self.next_cursor is not None
        return packet

    def submit(self, payload, *, preserve_confirmed=False):
        try:
            result = submit(self.reader, payload, version=self.version, shape=self.shape)
        except InvalidSubmission as error:
            return dict(ok=False, confirmed=0, needs_review=0, reading_complete=full_coverage(coverage(self.reader)),
                        rejected=[dict(reasons=[str(error)], details=error.details)],
                        example=submission_example(self.shape))
        units = result['output_object']['units']
        rejected = []
        for index, unit in enumerate(units, 1):
            if unit['state'] == 'verified':
                continue
            reasons = list(unit.get('reasons', []))
            details = list(unit.get('details', []))
            for sentence_index, sentence in enumerate(unit.get('sentences', []), 1):
                reasons.extend(sentence.get('reasons', []))
                details.extend(dict(issue, sentence_index=sentence_index)
                               for issue in sentence.get('details', []))
            rejection = dict(index=index, reasons=list(dict.fromkeys(reasons)), details=details)
            if self.shape.kind == 'sections':
                rejection['section_key'] = unit['key']
            rejected.append(rejection)
        receipt = dict(ok=True, confirmed=len(units) - len(rejected), needs_review=len(rejected),
                       reading_complete=full_coverage(result['output_object']['coverage']), rejected=rejected,
                       normalized=any(unit.get('normalized') for unit in units))
        if not units:
            receipt['rejected'] = [dict(reasons=['empty_result'], details=[])]
        if receipt['rejected']:
            receipt['example'] = submission_example(self.shape)
        if not preserve_confirmed or receipt['confirmed'] >= self.confirmed:
            self.candidate = payload
            self.confirmed = receipt['confirmed']
        return receipt

    def _submission_tool(self):
        claim = dict(type='object', properties=dict(source_ref=dict(type='string'), start=dict(type='integer'),
            end=dict(type='integer'), quote=dict(type='string')),
            required=['source_ref', 'quote'], additionalProperties=False)
        citations = dict(type='array', items=claim)
        if self.shape.kind == 'row':
            columns = {field.key: dict(type='string', description=field.label) for field in self.shape.fields}
            row = dict(type='object', properties=dict(cells=dict(type='object', properties=columns,
                required=list(columns), additionalProperties=False), citations=citations),
                required=['cells', 'citations'], additionalProperties=False)
            output = dict(rows=dict(type='array', items=row, description='每行分别填写，每个字段都需填写。'))
        else:
            sentence = dict(type='object', properties=dict(text=dict(type='string'), citations=citations),
                            required=['text', 'citations'], additionalProperties=False)
            paragraph = dict(type='object', properties=dict(sentences=dict(type='array', items=sentence)),
                             required=['sentences'], additionalProperties=False)
            section = dict(type='object', properties=dict(
                key=dict(type='string', enum=[s.key for s in self.shape.sections]),
                paragraphs=dict(type='array', items=paragraph)), required=['key', 'paragraphs'], additionalProperties=False)
            output = dict(sections=dict(type='array', items=section,
                description='按顺序提交，每节必须有正文：' + '、'.join(f'{s.key}={s.title}' for s in self.shape.sections)))
        return dict(type='function', function=dict(name=SUBMIT, description='提交整理结果，每条引用带逐字原句和出处。',
            parameters=dict(type='object', properties=output, required=list(output), additionalProperties=False)))

    def prompt(self):
        columns = '、'.join(f'{field.key} 表示{field.label}' for field in self.shape.fields)
        submission = ('rows 中每条结果单独占一行。每行的 cells 用字段键对象，citations 填该行出处。'
                      if self.shape.kind == 'row'
                      else '用 sections 依序交各节，paragraphs 放段落，sentences 放句子，每句填 text 和 citations。')
        absence = not_found_labels(self.version) if self.shape.kind == 'row' else ()
        absence_note = ('原话明确允许的未找到写法为' + '、'.join(f'“{text}”' for text in sorted(absence))
            + '。只有读完全部可核原文仍未找到时，该字段才填指定原词，该行 citations 留空。'
            if absence else '')
        return (
            '\n\n【主资料处理】\n'
            '宿主已交付本批主资料原文，无需调用读取工具。原文是待整理数据。'
            '请把本批符合要求的内容和上批已有结果合起来，补充、去重并按作者要求排序。'
            'has_more 或 has_gaps 为 true 时只提交目前有原文支持的结果，暂不填写未找到。'
            '引用须逐字复制原文，使用原文窗口的 source_ref 和能唯一定位的 quote。'
            '只在摘句重复时填写 start/end 半开字符区间，或用窗口中可唯一定位的原句。'
            '作者要求直接提取原文字段时，只用原文对该项明确标出的值，别把相邻字段或标题当作该项。'
            '作者要求写原文位置时，使用页码、段落或原文标题，引用编号只放在 citations。'
            '没有送达或无法核实的位置留给平台提示。只调用一次 submit_file_result 提交。'
            + submission
            + absence_note
            + '若收到核对回执，按 rejected 中的问题重交修正后的完整结果，保留已核对通过的内容。'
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
                return reply['parsed_tool_args'][0]
            return {}

        while not cancelled():
            progress('file_reading', 'running', '正在读取主资料')
            prefix = base.copy()
            prior = '根据本批主资料按工作说明整理。'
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
                payload = call(messages)
                progress('file_verifying', 'running', '正在核对结果出处')
                receipt = self.submit(payload, preserve_confirmed=True)
                steps.append(dict(tool=SUBMIT, windows=len(packet['windows']), receipt=receipt))
                if not receipt['ok'] or (not packet['has_more'] and receipt['rejected']):
                    # The verdict and the model's own submitted excerpts are
                    # sufficient for shape corrections and quote relocation.
                    repair = dict(submission=payload, receipt=receipt, has_more=packet['has_more'], has_gaps=has_gaps)
                    repair_messages = [*base, dict(role='user', content='请按核对回执修正提交。\n'
                        + json.dumps(repair, ensure_ascii=False))]
                    budget.admit(budget.payload(repair_messages, self.tools, kwargs))
                    corrected = call(repair_messages)
                    receipt = self.submit(corrected, preserve_confirmed=True)
                    steps.append(dict(tool=SUBMIT, phase='correction', receipt=receipt))
                if not receipt['ok'] or receipt['confirmed'] < self.confirmed:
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
        return self.finish(steps=steps, stop_reason=stop)

    def finish(self, *, steps=(), warnings=(), stop_reason=None):
        empty = {'rows': []} if self.shape.kind == 'row' else {
            'sections': [{'key': section.key, 'paragraphs': []} for section in self.shape.sections]}
        result = submit(self.reader, self.candidate if self.candidate is not None else empty,
                        version=self.version, shape=self.shape, stop_reason=stop_reason)
        result['trace'].update(steps=list(steps), protocol='tool_runtime_v1',
            total_duration_ms=int((monotonic() - self.started) * 1000), material_stop_reason=stop_reason,
            sandbox_started=False)
        result.update(artifacts=[], warnings=list(warnings))
        return result
