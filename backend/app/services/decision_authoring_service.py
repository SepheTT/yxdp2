"""Rules authoring on the existing exact creation-assistant route, never a runtime.

PG form revision is the write boundary. Model suggestions and resumable progress
live beside the form; PR2 owns all actual rule writes and confirmations.
"""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import re
from uuid import uuid4

from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion, parse_form
from app.schemas.decision import Decision
from app.schemas.decision_authoring import IdentifyOutput, DraftOutput, ChangeOutput
from app.services import authoring_assist_service as assistant
from app.services import authoring_assist_store as store
from app.services import authoring_form_service as forms
from app.services.decision_rules import validate, execute
from app.services.decision_rules.common import data
from app.services.document_structure_contract import TABLE_MATRIX_SAFE

MAX_SOURCE_CHARS = 24000
DOCUMENT_ROLES = {'reference', 'input_sample', 'output_sample', 'template'}
PROMPTS = Path(__file__).resolve().parents[1] / 'llm' / 'prompts' / 'decision_authoring'
CONFLICT = '内容刚有修改，请按最新内容重新整理'


def current(conn, form_draft_id, user_id, expected_revision):
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError(CONFLICT, 409)
    form = parse_form(row['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise forms.AuthoringFormError('请在对应能力中整理评分规则')
    return row, form


def remember(conn, *, form_draft_id, user_id, revision, key, value, token=None):
    def change(assist, row):
        if row['revision'] != revision:
            raise forms.AuthoringFormError(CONFLICT, 409)
        if token and (assist.get(key) or {}).get('request_id') != token:
            raise forms.AuthoringFormError(CONFLICT, 409)
        assist[key] = deepcopy(value)
    return store._update(conn, form_draft_id, user_id, change)


def _call(conn, model, context, *, user_id, task, llm_client=None):
    context = dict(context, object_type=task, instruction=(PROMPTS / (task + '.md')).read_text())
    # assistant._call preserves resolver, exact route, source audit and format retry.
    # Validate fake as well as real responses inside the retry boundary.
    class CheckedClient:
        def __init__(self):
            self.client = llm_client or assistant.LLMClient()

        def call_structured_exact(self, **kwargs):
            out, meta = self.client.call_structured_exact(**kwargs)
            parsed = model.model_validate(out).model_dump(mode='json', by_alias=True, exclude_none=True)
            if task == 'draft':
                if len({q['id'] for q in parsed['questions']}) != len(parsed['questions']):
                    raise ValueError('待确认问题的 id 不得重复')
                for question in parsed['questions']:
                    if not 2 <= len(question['options']) <= 3:
                        raise ValueError('每个问题需要 2 到 3 个不预选的选项')
                    target = question_target(question, parsed['decision'])
                    if target is None:
                        raise ValueError('每个问题的 rule_id 或 path 必须指向这份评分规则中的实际内容')
                    question['rule_id'] = target
                for key, node in nodes(parsed['decision']).items():
                    if key == 'conclusion':
                        continue
                    quote = (node.get('basis') or {}).get('quote')
                    if not quote or quote not in context['standard_text']:
                        raise ValueError('每条评分办法的 basis.quote 必须逐字引用所选标准原文')
            return parsed, meta

    return assistant._call(conn, model, context, user_id=user_id, purpose=task, llm_client=CheckedClient())


def identify(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, llm_client=None):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    available = [{'file_id': a.file_id, 'source': 'attachment'} for a in form.assets if a.role in DOCUMENT_ROLES]
    available += [{'file_id': f, 'source': 'library'} for f in form.basis_file_ids]
    named = assistant.match_documents(conn, re.findall(r'《([^》]+)》', assistant.assemble_body(form)),
        user_id=user_id, is_admin=is_admin, selected_file_ids=form.basis_file_ids)
    known = {a['file_id'] for a in available}
    available += [dict(file_id=c['file_id'], source='library', name=c['name']) for f in named
                  for c in f['candidates'] if c['file_id'] not in known]
    out, _ = _call(conn, IdentifyOutput, dict(author_text=assistant.assemble_body(form), sources=available),
                   user_id=user_id, task='identify', llm_client=llm_client)
    result = dict(status='done' if out else 'failed', revision=expected_revision,
                  **(out or dict(message='这次没能核对是否有固定标准，原文已保留，请重试。')))
    if out:
        allowed = {s['file_id'] for s in available}
        result['source_file_ids'] = [f for f in out['source_file_ids'] if f in allowed]
        result['sources'] = available
    result['assist'] = remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                                key='decision_identification', value=result)
    return result


def source_text(conn, form, *, source, file_ids, text, user_id, is_admin):
    """Use authorized current parsed content (including tables), never re-OCR or a model reader.

    Refuse oversized sources instead of silently drafting a fraction of a standard.
    This uses the same parsed-content owner as the library's original-text view.
    """
    if source == 'text':
        if not text.strip() or file_ids:
            raise forms.AuthoringFormError('请填写本院标准')
        if len(text) > MAX_SOURCE_CHARS:
            raise forms.AuthoringFormError('本院标准超过 24000 字，请缩小本次范围')
        return text.strip()
    if not file_ids or text.strip():
        raise forms.AuthoringFormError('请先选定标准文件')
    if source == 'attachment' and not set(file_ids) <= {a.file_id for a in form.assets if a.role in DOCUMENT_ROLES}:
        raise forms.AuthoringFormError('请从已上传的文档中选择标准')
    from app.services.library_file_service import get_file_or_raise
    from app.services.document_parsed_content_service import list_parsed_content, get_table_content
    from app.core.knowledge_reference_policy import is_reference_document
    parts, size = [], 0
    for fid in dict.fromkeys(file_ids):
        try:
            row = get_file_or_raise(conn, file_id=fid, user_id=user_id, is_admin=is_admin)
        except ValueError as exc:
            raise forms.AuthoringFormError('所选标准当前无法访问，请重新选择') from exc
        if row.get('lifecycle_status') != 'active' or source == 'library' and not is_reference_document(row):
            raise forms.AuthoringFormError('请选择资料库中有效的正式依据资料')
        cursor, body = None, []
        while True:
            try:
                page = list_parsed_content(conn, row, cursor=cursor, limit=100)
                for item in page['items']:
                    content = item.get('text') or ''
                    if item['kind'] == 'table':
                        table = get_table_content(conn, row, item['id'])
                        if table.get('matrix_status') != TABLE_MATRIX_SAFE:
                            raise forms.AuthoringFormError('标准中的表格结构还没有核清，请先在资料库核对表格，或直接填写本院标准')
                        lines = []
                        for cell in sorted(table.get('cells') or [], key=lambda c: (c.get('row_index', 0), c.get('column_index', 0))):
                            if not lines or lines[-1][0] != cell['row_index']:
                                lines.append((cell['row_index'], []))
                            lines[-1][1].append(cell.get('text') or '')
                        content = '\n'.join('\t'.join(line) for _, line in lines)
                    if item['kind'] not in ('text', 'table'):
                        continue
                    size += len(content)
                    if size > MAX_SOURCE_CHARS:
                        raise forms.AuthoringFormError('标准正文超过 24000 字，请选取本次需要的章节，或直接填写本院标准')
                    body.append(content)
            except forms.AuthoringFormError:
                raise
            except ValueError as exc:
                raise forms.AuthoringFormError('标准正文还不能读取，请先在资料库完成解析') from exc
            cursor = page.get('next_cursor')
            if not cursor:
                break
        if not any(b.strip() for b in body):
            raise forms.AuthoringFormError('没有读到标准正文，请补充文字或等待文件解析完成')
        parts.append('《' + row['original_name'] + '》\n' + '\n'.join(body))
    result = '\n\n'.join(parts)
    if len(result) > MAX_SOURCE_CHARS:
        raise forms.AuthoringFormError('标准正文超过 24000 字，请缩小本次标准范围')
    return result


def nodes(decision):
    """Address only declared display nodes, not arbitrary paths into a document."""
    found = {'conclusion': decision['conclusion']}
    for key in ('inputs', 'calculations', 'checks', 'manual'):
        for node in decision[key]:
            found[node['id']] = node
            for child in node.get('rows', []):
                found[child['id']] = child
            for child in node.get('items', []):
                found[node['id'] + '.' + child['id']] = child
    for node in decision['conclusion']['rows']:
        found[node['id']] = node
    return found


def question_target(question, decision):
    lookup = nodes(decision)
    if question.get('rule_id') in lookup:
        return question['rule_id']
    path = question.get('path') or ''
    if path.split('.')[0] in lookup:
        return path.split('.')[0]
    # Only read declared JSON fields and integer list positions; no expression
    # evaluation or writes through a model-supplied path.
    parts = re.findall(r'[A-Za-z_][A-Za-z_0-9]*|\d+', path)
    item, nearest = decision, None
    try:
        for part in parts:
            item = item[int(part)] if isinstance(item, list) and part.isdigit() else item[part]
            if isinstance(item, dict) and item.get('id') in lookup:
                nearest = item['id']
            if part == 'conclusion':
                nearest = 'conclusion'
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    return nearest


def questions_for(decision, questions, author_text, previous=None):
    """Mechanical errors can be saved as questions, never disappear on draft failure.

    Recompute mechanical questions after every rule write, removing ones that no
    longer apply. Author questions remain until actually answered.
    """
    checked, lookup = validate(decision), nodes(data(decision))
    result = [q.model_dump(exclude_none=True) if isinstance(q, DecisionQuestion) else deepcopy(q) for q in questions]
    result = [q for q in result if not q['id'].startswith('validator_')]
    for issue in checked['errors']:
        key = 'validator_' + hashlib.sha256(json.dumps(issue, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
        node = lookup.get(issue['id'], {})
        quote = (node.get('basis') or {}).get('author_text') or author_text[:4000] or '请核对所选标准原文'
        q = dict(id=key, rule_id=issue['id'] if issue['id'] in lookup else 'conclusion', path=issue['path'], question=issue['message'],
                 quote=quote[:4000], options=['按标准原文补充或调整', '我来说明本院口径'], status='open')
        # A still-blocking mechanical error cannot be dismissed by merely answering.
        result.append(q)
    if len(result) > 256:
        raise forms.AuthoringFormError('待确认问题超过 256 处，请缩小标准范围后重新整理')
    return [DecisionQuestion.model_validate(q) for q in result], checked


def draft(conn, *, form_draft_id, expected_revision, source, file_ids, text, user_id, is_admin=False, llm_client=None):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    existing = (row.get('assist_json') or {}).get('decision_draft') or {}
    from datetime import datetime, timezone
    if existing.get('status') == 'running' and existing.get('revision') == expected_revision:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(existing['started_at'])).total_seconds()
        if age < 600:
            return dict(status='running', revision=expected_revision)
    request_id = uuid4().hex
    progress = dict(status='running', request_id=request_id, revision=expected_revision,
                    started_at=datetime.now(timezone.utc).isoformat(), source=source, file_ids=file_ids, text=text)
    remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
             key='decision_draft', value=progress)
    try:
        standard = source_text(conn, form, source=source, file_ids=file_ids, text=text, user_id=user_id, is_admin=is_admin)
        conn.commit()  # Do not hold a DB transaction during the model call.
        out, _ = _call(conn, DraftOutput, dict(author_text=assistant.assemble_body(form), standard_text=standard),
                       user_id=user_id, task='draft', llm_client=llm_client)
        if out is None:
            raise forms.AuthoringFormError('这次没能整理出评分规则，作者输入已保留，可以调整标准后重试')
        decision = Decision.model_validate(out['decision'])
        author_text = assistant.assemble_body(form)
        pending = []
        for q in out['questions']:
            # A model may not pre-answer or invent an author's quotation.
            q.update(status='open', answer=None)
            if q['quote'] not in author_text:
                q['quote'] = (form.checks or form.purpose or form.name)[:4000]
            pending.append(q)
        for node in data(decision)['inputs']:
            if not node['missing'].get('basis') and not any(q.get('rule_id') == node['id'] for q in pending):
                pending.append(dict(id='missing_' + node['id'], rule_id=node['id'], path=node['id'] + '.missing',
                    question=node['label'] + '找不到判断依据时怎么算？', quote=(form.checks or form.purpose or form.name)[:4000],
                    options=['资料不足时待人工判断', '我来补充本院的处理办法'], status='open'))
            if node['type'] == 'datetime' and not any(q.get('rule_id') == node['id'] and '.meaning' in (q.get('path') or '') for q in pending):
                pending.append(dict(id='time_' + node['id'], rule_id=node['id'], path=node['id'] + '.meaning',
                    question='请确认' + node['label'] + '具体从哪件事、哪个时刻算起？', quote=(form.checks or form.purpose or form.name)[:4000],
                    options=['按“' + node['meaning'] + '”这个时刻', '我来说明本院采用的时刻'], status='open'))
        questions, checked = questions_for(decision, pending, form.checks or form.purpose or form.name)
        # Keep the recoverable result before applying it. The final PR2 CAS is the
        # only rule write; a concurrent edit never receives an old model proposal.
        progress.update(status='done', decision=data(decision), questions=[q.model_dump() for q in questions], validation=checked)
        remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                 key='decision_draft', value=progress, token=request_id)
        saved = forms.save_decision(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                                    decision=decision, questions=questions, user_id=user_id, is_admin=is_admin)
        conn.commit()
        return dict(status='done', draft=saved)
    except forms.AuthoringFormError as exc:
        if exc.status_code == 409:
            raise
        progress.update(status='failed', message=exc.code)
        remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                 key='decision_draft', value=progress, token=request_id)
        return dict(status='failed', message=exc.code)
    except Exception:
        # No raw model/parser error (or author content) in error text/logs.
        progress.update(status='failed', message='这次整理未完成，作者输入已保留，请稍后重试')
        remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                 key='decision_draft', value=progress, token=request_id)
        return dict(status='failed', message=progress['message'])


def proposal(conn, *, form_draft_id, expected_revision, target_id, instruction, user_id, question_id=None,
             is_admin=False, llm_client=None):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    if not form.decision:
        raise forms.AuthoringFormError('请先整理评分规则')
    before = data(form.decision)
    if target_id not in nodes(before):
        raise forms.AuthoringFormError('找不到需要修改的评分办法', 404)
    if question_id and not any(q.id == question_id for q in form.questions):
        raise forms.AuthoringFormError('找不到这个规则问题', 404)
    conn.commit()
    out, _ = _call(conn, ChangeOutput, dict(decision=before, target_id=target_id,
        author_change_request=instruction, author_text=assistant.assemble_body(form)), user_id=user_id, task='change', llm_client=llm_client)
    if not out:
        return dict(status='failed', message='这次没能整理出改法，你写的那句话已保留，请重试')
    after = data(out['decision'])
    old_node, new_node = nodes(before)[target_id], nodes(after).get(target_id)
    if new_node is None:
        raise forms.AuthoringFormError('助手改动超出了这一部分，请重新说明')
    allowed = deepcopy(before)
    selected = nodes(allowed)[target_id]
    selected.clear()
    selected.update(deepcopy(new_node))
    if allowed != after:
        raise forms.AuthoringFormError('助手改动超出了这一部分，请重新说明')
    current(conn, form_draft_id, user_id, expected_revision)
    result = dict(status='done', revision=expected_revision, target_id=target_id, instruction=instruction,
                  question_id=question_id, decision=after, validation=validate(after),
                  before=describe_node(old_node, before), after=describe_node(new_node, after), affected_examples=None)
    result['assist'] = remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                                key='decision_proposal', value=result)
    return result


def answer(conn, *, form_draft_id, question_id, expected_revision, answer, user_id, is_admin=False, llm_client=None):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    q = next((q for q in form.questions if q.id == question_id), None)
    if not q:
        raise forms.AuthoringFormError('找不到这个规则问题', 404)
    if q.id.startswith('time_') and q.options and answer == q.options[0]:
        updated = [item.model_copy(update=dict(status='answered', answer=answer)) if item.id == q.id else item for item in form.questions]
        return dict(status='applied', draft=save(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                    decision=form.decision, questions=updated, user_id=user_id, is_admin=is_admin))
    if q.id.startswith('missing_') and answer == '资料不足时待人工判断':
        decision = data(form.decision)
        nodes(decision)[q.rule_id]['missing'] = dict(action='unknown')
        updated = [item.model_copy(update=dict(status='answered', answer=answer)) if item.id == q.id else item for item in form.questions]
        return dict(status='applied', draft=save(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                    decision=Decision.model_validate(decision), questions=updated, user_id=user_id, is_admin=is_admin))
    # The existing PR2 endpoint remains the skip/status API. Arbitrary prose is
    # never treated as executable instructions; it always produces a reviewable diff.
    target = q.rule_id or q.path.split('.')[0]
    if target not in nodes(data(form.decision)):
        target = 'conclusion'
    return proposal(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, target_id=target,
                    instruction=answer, question_id=question_id, user_id=user_id, is_admin=is_admin, llm_client=llm_client)


def save(conn, *, form_draft_id, expected_revision, decision, questions, user_id, is_admin=False):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    if decision:
        questions, _ = questions_for(decision, questions, form.checks or form.purpose or form.name)
    changed = set((row.get('assist_json') or {}).get('decision_edited_ids') or [])
    if decision and form.decision:
        before = nodes(data(form.decision))
        changed.update(key for key, node in nodes(data(decision)).items() if before.get(key) != node)
    result = forms.save_decision(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                               decision=decision, questions=questions, user_id=user_id, is_admin=is_admin)
    result['assist'] = remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=result['revision'],
                                key='decision_edited_ids', value=sorted(changed))
    return result


def describe_condition(condition, decision):
    lookup = nodes(decision)
    def operand(value, related=None):
        if 'ref' in value:
            return reference_label(value['ref'], decision)
        literal = value.get('literal')
        if isinstance(literal, bool):
            return '是' if literal else '否'
        for o in lookup.get(related, {}).get('options', []):
            if (o.get('value') if o.get('value') is not None else o['id']) == literal:
                return o['label']
        return str(literal)
    if 'all' in condition or 'any' in condition:
        key = 'all' if 'all' in condition else 'any'
        return ('，并且' if key == 'all' else '，或者').join(describe_condition(c, decision) for c in condition[key])
    if 'not' in condition:
        return '不符合以下情况：' + describe_condition(condition['not'], decision)
    if 'state_is' in condition:
        states = dict(value='已有资料', absent='确认没有', incomplete='资料不足', unreadable='看不清', conflict='原文互相矛盾')
        return lookup.get(condition['state_is'], {}).get('label', '这项资料') + states[condition['status']]
    op = dict(eq='为', ne='不是', lt='不足', lte='不超过', gt='超过', gte='达到或超过', **{'in': '属于'})
    return operand(condition['left'], condition['right'].get('ref')) + op[condition['op']] + operand(condition['right'], condition['left'].get('ref'))


def reference_label(ref, decision):
    lookup = nodes(decision)
    if ref in lookup:
        return lookup[ref].get('label', '已核对的内容')
    parent, _, field = str(ref).rpartition('.')
    suffix = dict(hit='是否发生', hit_count='发生次数', unknown_count='尚未核清的次数').get(field)
    if suffix and any(n['id'] == parent for n in decision['checks']):
        return lookup[parent]['label'] + '的' + suffix
    return '已核对的内容'


def describe_node(node, decision):
    text = [node.get('label', '评分办法')]
    if node.get('instruction'):
        text.append(node['instruction'])
    if node.get('meaning'):
        text.append('采用的时间：' + node['meaning'])
    if node.get('when'):
        text.append(describe_condition(node['when'], decision))
    if 'value' in node:
        text.append('得分：' + str(node['value']))
    if 'result' in node:
        text.append('建议：' + next((o['label'] for o in decision['conclusion']['options'] if o['id'] == node['result']), '待人工判断'))
    for r in node.get('rows', []):
        text.extend(describe_node(r, decision))
    if 'missing' in node:
        missing = node['missing']
        selected = next((o['label'] for o in node.get('options', []) if (o.get('value') if o.get('value') is not None else o['id']) == missing.get('value')), str(missing.get('value')))
        text.append('找不到判断依据时：' + ('待人工判断' if missing['action'] == 'unknown' else '按已确认标准使用 ' + selected))
    if node.get('op') == 'sum':
        text.append('从 ' + str(node.get('init', 0)) + ' 开始，' + '；'.join(
            (reference_label(t['ref'], decision) if t.get('ref') else str(t.get('literal', '得分'))) + '，按 ' + str(t.get('weight', 1)) + ' 倍计入' for t in node['terms']))
        if node.get('max') is not None:
            text.append('最高 ' + str(node['max']))
        if node.get('min') is not None:
            text.append('最低 ' + str(node['min']))
    if node.get('op') == 'elapsed':
        def label(value):
            return nodes(decision).get(value.get('ref'), {}).get('label', str(value.get('literal', '指定时刻')))
        text.append('从' + label(node['from']) + '到' + label(node['to']) + '，按' + dict(minutes='分钟',hours='小时',days='天')[node['unit']] + '计算')
    if node.get('op') == 'count':
        text.append('统计：' + ('、'.join(nodes(decision).get(ref, {}).get('label', '已核对的资料') for ref in node.get('refs') or []) or nodes(decision).get(node.get('of'), {}).get('label', '已核对的记录')))
        if node.get('where'):
            text.append('只统计' + describe_condition(node['where'], decision))
    for child in node.get('items', []):
        text.extend(describe_node(child, decision))
    if node.get('reason'):
        text.append(node['reason'])
    return text


def calculate(conn, *, form_draft_id, expected_revision, decision, facts, user_id, is_admin=False):
    current(conn, form_draft_id, user_id, expected_revision)
    report = validate(decision)
    if not report['valid']:
        raise forms.AuthoringFormError('请先处理评分规则中需要确认的地方')
    try:
        result = execute(decision, {key: value.model_dump() if hasattr(value, 'model_dump') else value for key, value in facts.items()})
    except ValueError as exc:
        raise forms.AuthoringFormError('试算内容不能识别，请核对填写的资料') from exc
    d = data(decision)
    matched = next((r for r in d['conclusion']['rows'] if r['result'] == result['conclusion']['id']
                    and any(t.get('step') == 'selected' and t.get('id') == 'conclusion' and t.get('row_id') == r['id'] for t in result['trace'])), None)
    result['explanation'] = describe_condition(matched['when'], d) if matched else (
        '；'.join(r for r in result['conclusion'].get('reasons', [])) or '按已确认的评分标准计算')
    defaults = []
    for step in result['trace']:
        if step.get('step') == 'default':
            node = nodes(d).get(step['id'], {})
            value = next((o['label'] for o in node.get('options', []) if (o.get('value') if o.get('value') is not None else o['id']) == step['result']), str(step['result']))
            defaults.append(step['reason'] + '，按已确认标准使用 ' + value)
    if defaults:
        result['explanation'] += '；' + '；'.join(dict.fromkeys(defaults))
    result['scores'] = [dict(label=n['label'], value=result['calculations'].get(n['id'])) for n in d['calculations']]
    return result
