"""Prepare saved free-text answers for readers after the result and access checks."""

import json
import re

from app.llm.provider_quota import MESSAGE as QUOTA_MESSAGE, PUBLIC_MESSAGES as QUOTA_PUBLIC_MESSAGES
from app.services.common_result_exit_service import verify_submission
from app.services.tool_runtime.kb_citation_audit import KB_CITATION_UNVERIFIED_NOTICE, KB_CITATION_UNVERIFIED_WARNING


_FAILED = frozenset(('failed', 'cancelled', 'partial_failed', 'blocked'))
_EMPTY_OUTPUT = frozenset((
    '本轮未生成有效答复，需人工复核或重试。',
    '本次未形成可保存的答复；请复核任务要求后重试。',
))
_NO_ANSWER = '这次没有可查看的答复，请核对任务要求后重试。'
_REFERENCE_GAP = '附加资料没能核对，可稍后重试。'
_SAVED_CITATION_NOTICE = '⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。'
_GENERIC_FAILURE = '运行遇到系统错误，请稍后重新运行。'
_MISSING_KEYS_CODE = 'authoring_result_json_missing_keys'
_FAILURE_MESSAGES = {
    'retrieval_deadline_exceeded': '知识库检索超时，请稍后重新提问。',
    'provider_quota_exhausted': QUOTA_MESSAGE,
    'writing_full_source_too_large': '这份资料太长，当前写作方式一次读不完。请缩小资料范围后重试。',
    'record_writing_incomplete': '本次写作未完成，已生成的正文保留。',
    # The saved preview previously translated these codes in the browser.
    'workflow_encounter_batch_size_invalid': '请重新选择至少一份可运行的病历，再开始试跑。',
    'authoring_result_contract_missing': '该版本声明了结果契约，但版本里没有保存契约定义，无法校验输出。',
    'authoring_result_contract_invalid': '该版本的结果契约类型无效，请回到草稿修正输出约定。',
    'authoring_result_text_empty': '运行结束但没有产生任何文本输出。',
    'authoring_result_json_invalid': '输出不是合法 JSON，不符合该版本声明的结构化结果契约。',
    _MISSING_KEYS_CODE: '答复缺少必需内容，请核对任务要求后重试。',
    'authoring_result_file_missing': '该版本声明输出文件，但本次运行没有产生任何文件。',
    'deep_agent_preflight_failed': '试跑准备失败，请检查能力材料后重试。',
    'runtime_route_unavailable': '运行模型未配置，无法真实运行。',
    'user_stop': '本次运行已被手动停止。',
}
_TECHNICAL_ERROR = re.compile(
    r'^\s*[\[{]|Traceback|\b(?:\w*Error|Exception)\b|\bHTTP\s*\d{3}\b'
    r'|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b'
)
_ERROR_CODE_PATTERN = r'[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+'
_ERROR_CODE = re.compile(rf'(?<!\w){_ERROR_CODE_PATTERN}(?!\w)')
_ERROR_CODE_PREFIX = re.compile(rf'^`?{_ERROR_CODE_PATTERN}`?\s*[:：]\s*')
_ERROR_CODE_SUFFIX = re.compile(
    rf'(?:[（(]\s*`?{_ERROR_CODE_PATTERN}`?\s*[）)]|(?:\s*[·:：]\s*|[ \t]+)`?{_ERROR_CODE_PATTERN}`?)'
    r'(?=[。.!！?？]?\s*$)'
)
_CHINESE = re.compile(r'[\u3400-\u9fff]')
_TOOL = r'`(?P<tool>[a-z][a-z0-9_]+)`|(?P<bare_tool>[a-z][a-z0-9_]+)'
_EXPLICIT_DIAGNOSTIC = re.compile(
    r'(?:^ {0,3}(?:【需人工】)?(?:(?:[-*+] |\d+[.)] ))?|(?<=[。！？；])[ \t]*)'
    rf'调用工具[：:]\s*(?:{_TOOL})\s*·\s*'
    r'(?:`(?P<code>[a-z][a-z0-9_]+)`|(?P<bare_code>[a-z][a-z0-9_]+))'
    r'(?:[。！？；]|(?=[ \t]*$))',
)
# These two forms occur in the observed reference lookup result. Restrict the
# match to diagnostic bullets, excluding any separate citation or prose.
_SEARCH_DEADLINE = re.compile(
    r'^ {0,3}(?:【需人工】)?[-*+] `search_skill_kb` 工具对[^。！？；\[\]`]+?多次检索，'
    r'均因知识库检索服务超时[（(]`retrieval_deadline_exceeded`[）)]'
    r'返回空结果，未能命中原文片段[；。]?[ \t]*$',
)
_READ_TRUNCATED = re.compile(
    r'^ {0,3}(?:【需人工】)?[-*+] `read_reference_file` 读取的[^。！？；\[\]`]+?'
    r'在返回时被截断于文件前部[^。！？；\[\]`]*?[，,]'
    r'尚未到达[^。！？；\[\]`]+?[，,]因此未能取得[^。！？；\[\]`]+?原文[；。]?[ \t]*$',
)
_FENCE = re.compile(r'^ {0,3}(?:(?:[-*+]|\d+[.)]) )?(`{3,}|~{3,})(.*)$')
_NON_BODY = re.compile(r'^\s*(?:#{1,6}\s+.+|[-*_]{3,})?\s*$')
_INLINE_LITERAL = re.compile(
    r'(?P<ticks>`+)(?:(?!\n).)*?(?<!`)(?P=ticks)(?!`)'
    r'|!?\[[^\[\]\n]*\]\([^\n]*?\)|\[[^\[\]\n]*\](?:\[[^\[\]\n]*\])?'
    r'|“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"',
)


def _diagnostic_receipts(trace):
    """Use the same-run host preview; long previews may end mid-JSON."""
    receipts = set()
    for key in ('steps', 'tool_calls'):
        entries = trace.get(key)
        if not isinstance(entries, list):
            continue
        for step in entries:
            if not isinstance(step, dict) or not isinstance(step.get('tool'), str):
                continue
            tool = step['tool']
            preview = step.get('result_preview')
            if isinstance(preview, str):
                # The shipped failed-search payload puts its error code before
                # any large fields. The file reader puts its flag before text.
                try:
                    preview = json.loads(preview)
                except ValueError:
                    failure = re.match(r'^\{"ok": false, "error": "[^"\\]*", "error_code": "([a-z0-9_]+)"[,}]', preview)
                    truncated = preview.startswith('{"truncated": true,')
                    preview = ({'ok': False, 'error_code': failure[1]} if failure else
                               {'truncated': True} if truncated else {})
            if not isinstance(preview, dict):
                continue
            if preview.get('ok') is False or preview.get('error'):
                code = preview.get('error_code') or preview.get('error')
                if isinstance(code, str) and re.fullmatch(r'[a-z][a-z0-9_]+', code):
                    receipts.add((tool, code))
            if tool == 'read_reference_file' and preview.get('truncated') is True:
                receipts.add((tool, 'reference_file_truncated'))
    return receipts


def _clean_diagnostic_lines(output, receipts):
    fence = None
    reader_lines, diagnostics = [], []
    for original in output.splitlines(keepends=True):
        line = original.rstrip('\r\n')
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            if ((('search_skill_kb', 'retrieval_deadline_exceeded') in receipts and _SEARCH_DEADLINE.fullmatch(line))
                    or (('read_reference_file', 'reference_file_truncated') in receipts and _READ_TRUNCATED.fullmatch(line))):
                diagnostics.append(line)
                continue
            if '调用工具' not in line:
                reader_lines.append(original)
                continue

            def remove_if_receipted(match):
                tool = match['tool'] or match['bare_tool']
                code = match['code'] or match['bare_code']
                if (tool, code) not in receipts or any(
                    literal.start() <= match.start() < literal.end() or literal.start() < match.end() < literal.end()
                    for literal in literals
                ):
                    return match[0]
                diagnostics.append(match[0].strip())
                return ''

            literals = tuple(_INLINE_LITERAL.finditer(line))
            clean = _EXPLICIT_DIAGNOSTIC.sub(remove_if_receipted, line)
            if clean != line:
                if clean.strip():
                    reader_lines.append(clean + original[len(line):])
                continue
        reader_lines.append(original)
    text = ''.join(reader_lines)
    if diagnostics and all(_NON_BODY.fullmatch(line) for line in text.splitlines()):
        return None, diagnostics
    return text, diagnostics


def _project_evidence_floor(carrier, *, output, receipts):
    """Project the real text aliases of the floor without editing source quotations."""
    def rows(items, keys):
        return [
            {**item, **{key: _clean_diagnostic_lines(item[key], receipts)[0] for key in keys
                       if isinstance(item.get(key), str)}} if isinstance(item, dict) else item
            for item in items
        ]

    for key in ('output_object', 'evidence_floor'):
        floor = carrier.get(key)
        if not isinstance(floor, dict) or floor.get('schema_version') != 'evidence_floor/v1':
            continue
        copy = {k: v for k, v in floor.items() if k != 'original_output'}
        if 'output' in copy:
            copy['output'] = output
        if receipts:
            for field, text_fields in (('findings', ('conclusion', 'reason')),
                                       ('summary_notes', ('text',)), ('derived_sections', ('text',))):
                if isinstance(copy.get(field), list):
                    copy[field] = rows(copy[field], text_fields)
            manual = copy.get('manual_review')
            if isinstance(manual, dict) and isinstance(manual.get('items'), list):
                copy['manual_review'] = {**manual, 'items': rows(manual['items'], ('label',))}
        carrier[key] = copy


def clean_answer_text(output, trace):
    """Remove tool diagnostics confirmed by this run's receipts."""
    receipts = _diagnostic_receipts(trace) if isinstance(trace, dict) else set()
    return _clean_diagnostic_lines(output, receipts)[0] if output and receipts else output


def answer_material_for_organization(result):
    """Give the organizer the same clear text as the result reader, without changing the seal."""
    output = result['output']
    trace = result.get('trace')
    receipts = _diagnostic_receipts(trace) if isinstance(trace, dict) else set()
    carrier = {'output_object': result.get('output_object')}
    if receipts:
        output, _ = _clean_diagnostic_lines(output, receipts)
    _project_evidence_floor(carrier, output=output, receipts=receipts)
    return output, carrier['output_object']


def _business_reason(content):
    content = _ERROR_CODE_PREFIX.sub('', (content or '').strip())
    content = _ERROR_CODE_SUFFIX.sub('', content).strip()
    return content if _CHINESE.search(content) and not _TECHNICAL_ERROR.search(content) else None


def reader_failure_message(error, stage=None, receipts=()):
    if stage == 'provider_quota_exhausted':
        # Only a public quota text is shown as is; older or raw texts get the neutral one.
        text = error.strip() if isinstance(error, str) else ''
        return text if text in QUOTA_PUBLIC_MESSAGES else QUOTA_MESSAGE
    if not isinstance(error, str) or not error.strip():
        return _FAILURE_MESSAGES.get(stage) if isinstance(stage, str) else None
    error = error.strip()
    code, _, detail = error.partition(':')
    if code == _MISSING_KEYS_CODE:
        fields = [name.strip() for name in detail.split(',') if name.strip()]
        return '答复缺少必填内容：' + '、'.join(fields) + '。' if fields else _FAILURE_MESSAGES[code]
    content, diagnostics = _clean_diagnostic_lines(error, receipts)
    if public := _business_reason(content):
        return public
    code = code.strip('`')
    if code in _FAILURE_MESSAGES:
        return _FAILURE_MESSAGES[code]
    if isinstance(stage, str) and stage in _FAILURE_MESSAGES:
        return _FAILURE_MESSAGES[stage]
    if diagnostics and ('search_skill_kb', 'retrieval_deadline_exceeded') in receipts and any(
            'retrieval_deadline_exceeded' in line for line in diagnostics):
        return _FAILURE_MESSAGES['retrieval_deadline_exceeded']
    return _GENERIC_FAILURE


def _project_failure(payload, carrier, result, receipts, technical_access):
    stage = result.get('error_stage') or payload.get('error_stage')
    error = result.get('error_text') or result.get('error') or carrier.get('error')
    reader_error = reader_failure_message(error, stage, receipts)
    if error in ('record_writing_incomplete', 'writing_draft_empty'):
        from app.services.material_blocks.record_writing import DRAFT_EMPTY, DRAFT_EMPTY_MESSAGE, empty_draft_report
        report = result.get('output_object')
        writing = (report.get('record_writing') or {}) if isinstance(report, dict) else {}
        if error == DRAFT_EMPTY or empty_draft_report(writing):
            reader_error = DRAFT_EMPTY_MESSAGE
    for destination in (payload, carrier):
        for field in ('error', 'error_text'):
            if field in destination:
                destination[field] = reader_error
        if not technical_access:
            destination.pop('error_stage', None)
    return reader_error, [error] if technical_access and isinstance(error, str) and error != reader_error else []


def _reader_workflow_trace(workflow, receipts):
    nodes = workflow.get('nodes') if isinstance(workflow, dict) else workflow
    if not isinstance(nodes, list):
        return workflow
    public_nodes = []
    for node in nodes:
        if not isinstance(node, dict):
            public_nodes.append(node)
            continue
        projected = dict(node)
        code = projected.pop('error_code', None)
        if code or 'error_message' in node:
            projected['error_message'] = reader_failure_message(node.get('error_message') or code, code, receipts)
        if 'error' in node:
            projected['error'] = reader_failure_message(node['error'], code, receipts)
        public_nodes.append(projected)
    return {**workflow, 'nodes': public_nodes} if isinstance(workflow, dict) else public_nodes


def _remove_diagnostic_echoes(destination, receipts, exact):
    for field in ('warnings', 'reader_warnings'):
        warnings = destination.get(field)
        if isinstance(warnings, list):
            clean = []
            for warning in warnings:
                if not isinstance(warning, str):
                    clean.append(warning)
                elif warning.strip().strip('`') not in exact:
                    body, _ = _clean_diagnostic_lines(warning, receipts)
                    if body and any(code[0] in exact for code in _ERROR_CODE.finditer(body)):
                        body = _business_reason(body)
                    if body and body.strip():
                        clean.append(body)
            destination[field] = clean


def project_run_answer(payload, result, *, trace, technical_access, analysis=None):
    """Replace the public text alias, leaving persisted output and its seal intact."""
    carrier = payload if analysis is None else analysis
    output = carrier.get('output')
    report = result.get('output_object')
    status = payload.get('status')
    trace = trace if isinstance(trace, dict) else {}
    receipts = _diagnostic_receipts(trace)
    if not technical_access and 'workflow_trace' in payload:
        payload['workflow_trace'] = _reader_workflow_trace(payload['workflow_trace'], receipts)
    failure = result.get('error_text') or result.get('error')
    failure_text = str(failure or '').strip()
    reader_error, technical_errors = (None, [])
    if status in _FAILED:
        reader_error, technical_errors = _project_failure(payload, carrier, result, receipts, technical_access)
    structured = report and (not isinstance(report, dict) or report.get('schema_version') != 'evidence_floor/v1')
    answer = not structured and 'output' in carrier and (output is None or isinstance(output, str))
    reader_text, diagnostics = _clean_diagnostic_lines(output, receipts) if answer and output and receipts else (output, [])
    original_text = output.strip() if answer and output else ''
    if original_text and status in _FAILED:
        # A failed or cancelled process can have a saved draft. Only the host's
        # existing submission receipt proves this body was through publication.
        try:
            published = original_text not in _EMPTY_OUTPUT and original_text != failure_text and verify_submission(
                {'output': output, 'output_object': report, 'trace': trace},
                run_id=payload['run_id'], version_id=result.get('skill_version_id') or payload.get('skill_version_id'),
            )
        except (AttributeError, KeyError, ValueError):
            published = False
        if not published:
            reader_text = None
            for key in ('output_object', 'evidence_floor'):
                if isinstance(carrier.get(key), dict) and carrier[key].get('schema_version') == 'evidence_floor/v1':
                    carrier[key] = None
            if not reader_error:
                payload['answer_notice'] = _NO_ANSWER
    shown_citation_notice = False
    if answer:
        head, separator, body = (reader_text or '').partition('\n\n')
        if head in (_SAVED_CITATION_NOTICE, KB_CITATION_UNVERIFIED_NOTICE):
            reader_text = KB_CITATION_UNVERIFIED_NOTICE + separator + body
            shown_citation_notice = not payload.get('result_view')
        carrier['output'] = reader_text
        _project_evidence_floor(carrier, output=reader_text, receipts=receipts)
    if diagnostics and not reader_error:
        payload['answer_notice'] = _REFERENCE_GAP if reader_text else _NO_ANSWER
    if diagnostics or status in _FAILED:
        exact = {line.strip() for line in diagnostics}
        exact.update(code for _, code in receipts)
        if _ERROR_CODE.fullmatch(failure_text) or failure_text.startswith(_MISSING_KEYS_CODE + ':'):
            exact.add(failure_text)
        if status in _FAILED and diagnostics and original_text == failure_text:
            exact.add(failure_text)
        _remove_diagnostic_echoes(payload, receipts, exact)
        if carrier is not payload:
            _remove_diagnostic_echoes(carrier, receipts, exact)
    if shown_citation_notice:
        # The visible paragraph already explains this warning. The saved audit is untouched.
        for destination in (payload,) if carrier is payload else (payload, carrier):
            for field in ('warnings', 'reader_warnings'):
                if isinstance(destination.get(field), list):
                    destination[field] = [warning for warning in destination[field]
                                          if warning != KB_CITATION_UNVERIFIED_WARNING]
    if technical_access and (diagnostics or technical_errors):
        payload['answer_diagnostics'] = list(dict.fromkeys([*diagnostics, *technical_errors]))
