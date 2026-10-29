"""Rules authoring on the existing exact creation-assistant route, never a runtime.

PG form revision is the write boundary. Model suggestions and resumable progress
live beside the form; PR2 owns all actual rule writes and confirmations.
"""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import logging
import re
from uuid import uuid4

from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion, parse_form
from app.schemas.decision import Decision
from app.schemas.decision_authoring import IdentifyOutput, ChangeOutput, OutlineOutput, PartOutput
from app.schemas.decision_authoring_normalization import format_error
from app.services import decision_authoring_chunks as chunks
from app.services import decision_authoring_policy as policy
from app.core.database import get_conn, utc_now_iso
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


def _call(conn, model, context, *, user_id, task, llm_client=None, known_nodes=()):
    context = dict(context, object_type=task, instruction=(PROMPTS / (task + '.md')).read_text())
    # assistant._call preserves resolver, exact route, source audit and format retry.
    # Validate fake as well as real responses inside the retry boundary.
    class CheckedClient:
        def __init__(self):
            self.client = llm_client or assistant.LLMClient()

        def call_structured_exact(self, **kwargs):
            if task == 'outline':
                kwargs['context'].pop('standard_text', None)
            if task == 'part':
                kwargs['context']['part'].pop('standard_text', None)
            conn.commit()  # The exact-route lookup is complete; release its read transaction before IO.
            out, meta = self.client.call_structured_exact(**kwargs)
            from app.schemas.decision_authoring_normalization import normalize_output
            known = context.get('part_rules', {}) if task == 'change' else context.get('outline', {}) if task == 'part' else {}
            out = normalize_output(out, known_nodes=[known, *known_nodes]) if task in ('change', 'part') else out
            parsed = model.model_validate(out).model_dump(mode='json', by_alias=True, exclude_none=True)
            if task == 'outline':
                chunks.plan_parts(parsed, context['standard_text'])
                # Unknown facts and unmatched rows already go to manual review by fixed platform rules;
                # a sourceless catch-all the model added is redundant, not a rule of the standard.
                parsed['manual'] = [m for m in parsed.get('manual', [])
                                    if (m.get('basis') or {}).get('quote') or (m.get('basis') or {}).get('author_text')]
                global_nodes = {k: v for k, v in parsed.items() if k != 'sections' and k != 'questions'}
                chunks.attribute_quotes(global_nodes, context['standard_text'], context.get('author_text', ''),
                                        '全局规则必须逐字引用标准原文或你的原话')
                ids = list(chunks.walk_ids(global_nodes))
                if any(not key.startswith('global_') for key in ids) or len(ids) != len(set(ids)):
                    raise ValueError('全局规则 id 必须唯一并使用 global_ 前缀')
                missing_policy = parsed.get('missing_policy')
                if missing_policy and missing_policy['author_text'] not in context.get('author_text', ''):
                    raise ValueError('缺资料口径必须逐字引用作者原话')
                skeleton = dict(inputs=parsed['inputs'], calculations=[parsed['total']], checks=[],
                                manual=parsed['manual'], conclusion=parsed['conclusion'])
                # Question ids and anchors are host bookkeeping: normalize rather than reject.
                known = nodes(skeleton)
                for n, q in enumerate(parsed['questions'], 1):
                    if not q['id'].startswith('global_'):
                        q['id'] = f"global_q{n}_{q['id']}"[:64]
                    if question_target(q, skeleton) is None:
                        q['rule_id'] = 'conclusion'
                        q.pop('path', None)
                    if q.get('related_rule_ids'):
                        q['related_rule_ids'] = [t for t in q['related_rule_ids'] if t in known]
                question_ids = [q['id'] for q in parsed['questions']]
                if len(question_ids) != len(set(question_ids)):
                    raise ValueError('全局问题 id 不得重复')
                chunks.require_local_valid(parsed, outline=True)
            if task == 'part':
                from app.schemas.decision_choice import canonical_choices
                parsed = canonical_choices(parsed, context['outline']['inputs'])
                errors = []
                try:
                    chunks.check_part(parsed, context['part'], context['outline']['inputs'], context.get('author_text', ''))
                except ValueError as exc:
                    errors.append(str(exc))
                errors.extend(f"{e['id']}：{e['message']}" for e in chunks.local_validation(parsed, context['outline']['inputs']))
                if errors:
                    raise chunks.LocalRuleError('\n'.join(e[:220] for e in list(dict.fromkeys(errors))[:6]))
            if task in ('outline', 'part'):
                for q in parsed['questions']:
                    if q.get('kind') == 'format':
                        raise chunks.LocalRuleError('请直接修正格式问题，不要让作者决定类型、引用或选项的编排')
                    if not 2 <= len(q['options']) <= 3:
                        raise ValueError('每个问题需要2到3个选项')
            if task == 'change':
                # Current author instruction and unchanged, saved author provenance
                # are both legitimate; arbitrary new author_text is not.
                author_words = '\n'.join(filter(None, [context.get('author_text', ''),
                    context.get('author_answer', context.get('author_change_request', '')),
                    *chunks.quotes(context.get('target'), 'author_text')]))
                chunks.attribute_quotes(parsed['node'], context['standard_text'], author_words,
                                        '改后的引文必须来自本部分标准原文或你的原话')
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
                    if not chunks.quoted(quote, context['standard_text']):
                        raise ValueError('每条评分办法的 basis.quote 必须逐字引用所选标准原文')
            return parsed, meta

    return assistant._call(conn, model, context, user_id=user_id, purpose=task,
                           llm_client=CheckedClient(), error_formatter=format_error, format_attempts=3 if task in ('part', 'outline') else 2)


def identify(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, llm_client=None, not_needed=False):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    if not_needed:
        # Bound to this revision: editing the description identifies again and drops the choice.
        result = dict(status='done', revision=expected_revision, has_fixed_rules=False, author_declined=True,
                      reason='你选择了不用规则表，按描述判断。', source_file_ids=[])
        result['assist'] = remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                                    key='decision_identification', value=result)
        return result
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
                            # Keep a physical table row indivisible for outline
                            # locators, including cells containing line breaks.
                            lines[-1][1].append(re.sub(r'[\r\n]+', ' ', cell.get('text') or ''))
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


def author_sentence(quote, author_text):
    """Only a located sentence is author provenance; never substitute the body."""
    if not quote or not author_text:
        return ''
    flat = re.sub(r'\s+', '', quote)
    if not flat or len(flat) > 400:
        return ''
    for sentence in re.split(r'(?<=[。！？!?；;])|\n', author_text):
        if flat in re.sub(r'\s+', '', sentence) and len(sentence) <= 400:
            return sentence.strip()
    return ''


def unchanged_answer(question, answer, decision):
    # Only explicit, offered confirmations have deterministic meaning. Arbitrary
    # prose and changes to business policy still require a reviewed model diff.
    if answer not in question.options:
        return False
    if answer in ('维持原样', '保持原样', '保持现有规则', '不修改'):
        return True
    match = re.fullmatch(r'统一使用(\d+)\s*[/／]\s*(\d+)分界', answer)
    if question.topic != 'score_thresholds' or not match:
        return False
    lookup = {n['id']: n for n in decision.get('inputs', [])}
    thresholds, groups = [], {}
    def leaves(c):
        if 'all' in c:
            return [leaf for child in c['all'] for leaf in leaves(child)]
        # A confirmation is only deterministic for the simple table shape we
        # can inspect completely. Complex boolean conditions still get a diff.
        if 'op' not in c:
            raise ValueError('complex condition')
        return [c]
    try:
        for row in decision['conclusion']['rows']:
            scope, values = [], []
            for c in leaves(row['when']):
                left, right = c['left'], c['right']
                if 'literal' in left and 'ref' in right:
                    left, right = right, left
                if 'ref' not in left or 'literal' not in right:
                    return False
                literal = right['literal']
                if type(literal) in (int, float):
                    thresholds.append((left['ref'], literal))
                    values.append(literal)
                elif lookup.get(left['ref'], {}).get('type') == 'choice':
                    if c['op'] != 'eq' or not isinstance(literal, str):
                        return False
                    scope.append((left['ref'], literal))
            if values:
                groups.setdefault(tuple(sorted(scope)), set()).update(values)
    except ValueError:
        return False
    expected = {int(match[1]), int(match[2])}
    return bool(thresholds) and len({ref for ref, _ in thresholds}) == 1 and all(values == expected for values in groups.values())


def questions_for(decision, questions, author_text, previous=None):
    """Only business decisions are questions. Technical failures stay in validation."""
    checked, lookup = validate(decision), nodes(data(decision))
    result = [q.model_dump(exclude_none=True) if isinstance(q, DecisionQuestion) else deepcopy(q) for q in questions]
    # Retire old validator-to-question records. Blocking errors are still visible
    # and enforced by validation/confirmation/publish, not dismissible questions.
    result = [q for q in result if not q['id'].startswith(('validator_', 'boundary_'))]
    if previous:
        # Split rows and retired placeholders must not leave dangling question anchors.
        aliases = {}
        removed_manual = {n['id'] for n in previous['manual']} - set(lookup)
        for key in nodes(previous):
            owner = change_target(key, previous)
            if key not in lookup and owner != key and owner in lookup:
                aliases[key] = owner
        for q in result:
            old_target = question_target(q, previous)
            if old_target in aliases or old_target in removed_manual:
                q['rule_id'] = aliases.get(old_target, 'conclusion')
                q.pop('path', None)
            q['related_rule_ids'] = list(dict.fromkeys(aliases.get(t, t) for t in q.get('related_rule_ids', [])
                                                      if t not in removed_manual))
    for q in result:
        if any(target not in lookup for target in q.get('related_rule_ids', [])):
            raise forms.AuthoringFormError('合并的问题引用了不存在的评分办法')
    if any(q.get('kind') == 'format' for q in result):
        raise forms.AuthoringFormError('部分评分办法尚未整理好，请重试对应部分')
    for issue in checked['errors']:
        if issue['code'] not in ('gap', 'overlap'):
            continue
        if any(q.get('rule_id') == issue['id'] or issue['id'] in q.get('related_rule_ids', []) or
               issue['id'] == 'conclusion' and q.get('rule_id') in {'global_total', 'conclusion'} for q in result):
            continue
        node = lookup.get(issue['id'], {})
        key = 'boundary_' + hashlib.sha256(json.dumps(issue, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
        result.append(dict(id=key, rule_id=issue['id'] if issue['id'] in lookup else 'conclusion',
            question=issue['message'], quote=author_sentence((node.get('basis') or {}).get('author_text'), author_text),
            options=['按标准原文补充或调整', '我来说明本院口径'], status='open'))
    checked['valid'] = not checked['errors']
    for q in result:
        q['quote'] = author_sentence(q.get('quote'), author_text)
    result = policy.deduplicate_questions(result)
    if len(result) > 256:
        raise forms.AuthoringFormError('业务问题过多，请按章节分开整理；已有问题不会被静默省略')
    return [DecisionQuestion.model_validate(q) for q in result], checked


def finish_questions(decision, pending_questions, form, declared_policy=None, standard_text=''):
    author_text = assistant.assemble_body(form)
    missing_policy = policy.author_missing_policy(author_text)
    standard_policy = policy.author_missing_policy(standard_text)
    if not missing_policy and standard_policy and standard_policy['action'] == 'manual':
        missing_policy = standard_policy
    if not missing_policy and declared_policy:
        if not chunks.quoted(declared_policy['author_text'], author_text):
            raise forms.AuthoringFormError('缺资料口径不是作者原话，请重新整理大纲')
        missing_policy = dict(action=declared_policy['action'], basis=dict(author_text=declared_policy['author_text']))
    prior_policy = next((q for q in form.questions if q.id == policy.GLOBAL_MISSING_ID and q.status == 'answered' and q.answer in (policy.LOWEST, policy.MANUAL)), None)
    if not missing_policy and prior_policy:
        missing_policy = dict(action='minimum' if prior_policy.answer == policy.LOWEST else 'manual', basis=dict(author_text=prior_policy.answer))
    raw = data(decision)
    policy.apply_missing_policy(raw, missing_policy)
    decision.inputs = Decision.model_validate(raw).inputs
    pending = []
    if len({q['id'] for q in pending_questions}) != len(pending_questions):
        raise forms.AuthoringFormError('待确认问题编号重复，请重新整理对应部分')
    for original in pending_questions:
        q = deepcopy(original)
        target = question_target(q, raw)
        if target is None:
            raise forms.AuthoringFormError('待确认问题没有对应评分办法，请重新整理对应部分')
        q['rule_id'] = target
        q.update(status='open', answer=None)
        q['quote'] = author_sentence(q.get('quote'), author_text)
        missing_question = (q.get('kind') == 'missing' or
            re.search(r'(资料|数据|依据|证据)', q['question']) and
            re.search(r'(缺失|查不到|无数据|无法提供|不能提供|资料不足|找不到)', q['question']))
        if missing_question and not re.search(r'(为\s*0|为零|除数)', q['question']):
            # Covered globally; individual exceptions stay editable in step ③.
            continue
        pending.append(q)
    if prior_policy:
        pending.append(prior_policy.model_dump(exclude_none=True))
    material_inputs = [n for n in raw['inputs'] if n['source'] == 'material']
    if not missing_policy and material_inputs:
        pending.append(dict(id=policy.GLOBAL_MISSING_ID, rule_id=material_inputs[0]['id'],
            question='评分项目找不到判断依据时，统一怎样处理？单项例外之后仍可修改。',
            quote='', options=[policy.LOWEST, policy.MANUAL], status='open'))
    for node in material_inputs:
        grounded_time = node['type'] == 'datetime' and any(
            text and text in source for text in (node.get('meaning'), node.get('label'))
            for source in (author_text, standard_text, (node.get('basis') or {}).get('quote', '')))
        if grounded_time:
            pending = [q for q in pending if not (q.get('rule_id') == node['id'] and
                (q['id'].startswith('time_') or (q.get('path') or '').endswith('.meaning')))]
        if node['type'] == 'datetime' and not grounded_time and not any(q.get('rule_id') == node['id'] and '.meaning' in (q.get('path') or '') for q in pending):
            pending.append(dict(id='time_' + node['id'], rule_id=node['id'], path=node['id'] + '.meaning',
                question='请确认' + node['label'] + '具体从哪件事、哪个时刻算起？', quote='',
                options=['按“' + node['meaning'] + '”这个时刻', '我来说明本院采用的时刻'], status='open'))
    return questions_for(decision, pending, author_text)


def _persist_progress(conn, args, progress):
    progress['updated_at'] = utc_now_iso()
    remember(conn, form_draft_id=args['form_draft_id'], user_id=args['user_id'],
             revision=args['expected_revision'], key='decision_draft', value=progress, token=progress['request_id'])


def _failure_message(error):
    import httpx
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return '这部分整理用时过长，已完成的内容仍保留，可以单独重试。'
    if getattr(error, 'reason_code', None) in ('route_unavailable', 'authoring_model_unqualified'):
        return '当前创建助手模型还不能使用，请联系管理员检查模型配置后重试。'
    return '返回的评分办法或原文依据未核对通过，请重试这一部分。'


def draft(conn, *, form_draft_id, expected_revision, source, file_ids, text, user_id, is_admin=False,
          retry_failed=False, llm_client=None):
    """Claim under the form row lock, then return before any model work."""
    from datetime import datetime, timezone
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError(CONFLICT, 409)
    existing = (row.get('assist_json') or {}).get('decision_draft') or {}
    same = (existing.get('revision') == expected_revision and existing.get('source') == source and
            existing.get('file_ids') == file_ids and existing.get('text') == text)
    if existing.get('status') == 'running' and existing.get('revision') == expected_revision:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(existing.get('updated_at') or existing['started_at'])).total_seconds()
        if age < 600:
            if not same:
                raise forms.AuthoringFormError('正在整理另一份标准，请等待完成或稍后重试', 409)
            conn.commit()
            return dict(status='running')
    if retry_failed and not same:
        raise forms.AuthoringFormError('标准或需求已变化，请重新整理全部规则')
    progress = deepcopy(existing) if retry_failed else {}
    if not retry_failed:
        progress['saved_at'] = existing.get('saved_at') or (existing.get('updated_at') if existing.get('status') == 'done' else None)
    progress.update(status='running', request_id=uuid4().hex, revision=expected_revision, started_at=utc_now_iso(),
                    updated_at=utc_now_iso(), source=source, file_ids=file_ids, text=text,
                    stage='parts' if progress.get('outline') else 'outline', message=None, current_part=None)
    remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
             key='decision_draft', value=progress)
    args = dict(form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id, is_admin=is_admin)
    try:
        _submit_draft(args, progress, llm_client)
    except Exception:
        progress.update(status='failed', message='后台整理未能启动，请重试；已经完成的部分仍保留。')
        _persist_progress(conn, args, progress)
        return dict(status='failed', message=progress['message'])
    return dict(status='running')


def _submit_draft(args, progress, llm_client=None):
    # Existing form trial/general-task pool; no new queue, service or executor.
    from app.services.general_task_service import _EXECUTOR
    _EXECUTOR.submit(_background_draft, args, progress, llm_client)


def _background_draft(args, progress, llm_client=None):
    with get_conn() as conn:
        run_draft(conn, args, progress, llm_client=llm_client)


def run_draft(conn, args, progress, *, llm_client=None):
    """Also callable by the local acceptance script, with the same persisted checkpoints."""
    try:
        _, form = current(conn, args['form_draft_id'], args['user_id'], args['expected_revision'])
        # Freeze the authorized source once. Retries use exactly the same snapshot.
        if not progress.get('standard_text'):
            progress['standard_text'] = source_text(conn, form, source=progress['source'], file_ids=progress['file_ids'],
                text=progress['text'], user_id=args['user_id'], is_admin=args['is_admin'])
        standard = progress['standard_text']
        conn.commit()
        if progress.get('outline') and chunks.local_validation(progress['outline'], outline=True):
            progress.pop('outline')
        if not progress.get('outline'):
            context = dict(author_text=assistant.assemble_body(form),
                standard_lines='\n'.join(f'{i}: {line}' for i, line in enumerate(standard.splitlines(), 1)))
            # standard_text is checked by the host, omitted from the actual prompt to avoid duplication.
            out, error = _call(conn, OutlineOutput, dict(context, standard_text=standard),
                user_id=args['user_id'], task='outline', llm_client=llm_client)
            if out is None:
                # Keep the technical reason for diagnosis (not shown as author text).
                progress['outline_detail'] = format_error(error) if error else None
                raise forms.AuthoringFormError('标准大纲未整理完成。' + _failure_message(error))
            progress.pop('outline_detail', None)
            progress.update(outline=out, parts=chunks.plan_parts(out, standard), results={})
        parts, results = progress['parts'], progress['results']
        for part in parts:
            saved = results.get(part['prefix'])
            if saved:
                try:
                    chunks.check_part(saved, part, progress['outline']['inputs'], assistant.assemble_body(form))
                    chunks.require_local_valid(saved, progress['outline']['inputs'])
                except ValueError:
                    del results[part['prefix']]
        progress.update(stage='parts', total=len(parts), done=len(results), failed_parts=[])
        _persist_progress(conn, args, progress)
        index = 0
        while index < len(parts):
            part = parts[index]
            index += 1
            if part['prefix'] in results:
                continue
            progress.update(current_part=part['name'], current_index=index, total=len(parts))
            _persist_progress(conn, args, progress)
            conn.commit()
            # No other part's source, results or full standard enters this call.
            overview = {key: value for key, value in progress['outline'].items() if key != 'sections'}
            overview['missing_policy'] = policy.author_missing_policy(assistant.assemble_body(form)) or progress['outline'].get('missing_policy')
            overview['sections'] = [dict(name=s['name'], prefix=s['prefix']) for s in progress['outline']['sections']]
            out, error = _call(conn, PartOutput, dict(author_text=assistant.assemble_body(form), outline=overview,
                part=part, standard_text=part['standard_text']), user_id=args['user_id'], task='part', llm_client=llm_client)
            if out is None and not isinstance(error, chunks.LocalRuleError) and len(part['items']) > 1:
                # Usually an answer that outgrew the output budget: redraft item by item instead of failing.
                parts[index - 1:index] = chunks.split_part(part, standard)
                index -= 1
                progress['total'] = len(parts)
            elif out is None:
                progress['failed_parts'].append(dict(prefix=part['prefix'], name=part['name'],
                    message=_failure_message(error), detail=format_error(error) if error else None))
            else:
                results[part['prefix']] = out
                progress['done'] = len(results)
            _persist_progress(conn, args, progress)
        if progress['failed_parts']:
            progress.update(status='failed', message='部分评分办法还没整理完成，已完成的部分已保存。请重试失败的部分。')
            _persist_progress(conn, args, progress)
            return dict(status='failed', message=progress['message'])
        raw, pending = chunks.assemble(progress['outline'], parts, results)
        decision = Decision.model_validate(raw)
        # A new draft replaces the rules. Old answers, including the shared
        # missing-data choice, must be checked again against the new standard.
        questions, checked = finish_questions(decision, pending, form.model_copy(update={'questions': []}), progress['outline'].get('missing_policy'), standard)
        # Hold the row lock across the final CAS and progress save. Never publish done before the rule write.
        row = forms._owned(conn, args['form_draft_id'], args['user_id'], for_update=True)
        if (row.get('assist_json') or {}).get('decision_draft', {}).get('request_id') != progress['request_id']:
            raise forms.AuthoringFormError(CONFLICT, 409)
        # save_decision commits internally. Write the completion checkpoint in
        # that same transaction, so observers can never see rules without done.
        from psycopg.types.json import Jsonb
        progress.update(status='done', current_part=None, validation=checked, revision=args['expected_revision'] + 1, saved_at=utc_now_iso())
        assist = deepcopy(row.get('assist_json') or {})
        assist['decision_draft'] = progress
        conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                     (Jsonb(assist), args['form_draft_id']))
        saved = forms.save_decision(conn, form_draft_id=args['form_draft_id'], expected_revision=args['expected_revision'],
            decision=decision, questions=questions, user_id=args['user_id'], is_admin=args['is_admin'])
        conn.commit()
        return dict(status='done', draft=forms.get_form(conn, form_draft_id=args['form_draft_id'], user_id=args['user_id']))
    except Exception as exc:
        conn.rollback()
        if isinstance(exc, forms.AuthoringFormError) and exc.status_code == 409:
            # A changed form or replaced task owns the new state. Do not overwrite it.
            return dict(status='failed', message=CONFLICT)
        message = exc.code if isinstance(exc, forms.AuthoringFormError) else _failure_message(exc)
        if progress.get('stage') == 'parts':
            progress['failed_parts'] = [dict(prefix=p['prefix'], name=p['name'], message='这一部分尚未完成，可以重试。')
                for p in progress.get('parts', []) if p['prefix'] not in progress.get('results', {})]
        logging.getLogger(__name__).warning('decision_draft_failed exception_type=%s', type(exc).__name__)
        progress.update(status='failed', message=message, revision=args['expected_revision'])
        _persist_progress(conn, args, progress)
        return dict(status='failed', message=message)


def _executable(decision):
    """The rules without provenance text: what the executor would actually compute."""
    def strip(value):
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if k != 'basis'}
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value
    return strip(decision)


def _restore_basis(after, before):
    old = nodes(before)
    for key, node in nodes(after).items():
        if key in old and 'basis' in old[key]:
            node['basis'] = deepcopy(old[key]['basis'])
        elif key in old:
            node.pop('basis', None)


def change_target(target_id, decision):
    # A row cannot split itself while retaining its id; edit its owning table.
    for key, node in nodes(decision).items():
        if any(row['id'] == target_id for row in node.get('rows', [])):
            return key
    return target_id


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
    progress = (row.get('assist_json') or {}).get('decision_draft') or {}
    question = next((q for q in form.questions if q.id == question_id), None)
    targets = list(dict.fromkeys(change_target(t, before) for t in
        [target_id, *(question.related_rule_ids if question else [])]))
    target_id = targets[0]
    request = (f'问题：{question.question}\n原文：{question.quote or ""}\n作者回答：{instruction}'
               if question else instruction)
    def change_one(base, target_id):
        part = next((p for p in progress.get('parts', []) if target_id.startswith(p['prefix'])), None)
        old_node = nodes(base)[target_id]
        global_target = target_id == 'conclusion' or target_id.startswith('global_')
        scoped = {}
        for key in ('inputs', 'calculations', 'checks', 'manual'):
            scoped[key] = []
            for node in base[key]:
                contains_target = (node['id'] == target_id or any(c['id'] == target_id for c in node.get('rows', [])) or
                    any(node['id'] + '.' + c['id'] == target_id for c in node.get('items', [])))
                belongs = node['id'].startswith(part['prefix'] if part else 'global_')
                if (part and belongs) or (not part and global_target and belongs) or (not part and contains_target):
                    scoped[key].append(deepcopy(node))
        if target_id == 'conclusion' or any(r['id'] == target_id for r in base['conclusion']['rows']):
            scoped['conclusion'] = deepcopy(base['conclusion'])
        standard = part['standard_text'] if part else '\n'.join(dict.fromkeys(
            q for q in chunks.quotes([scoped, old_node]) if q))
        conn.commit()
        out, _ = _call(conn, ChangeOutput, dict(part_rules=scoped, target=old_node, standard_text=standard, target_id=target_id,
            author_change_request=request, author_answer=instruction, author_text=assistant.assemble_body(form)), user_id=user_id, task='change', llm_client=llm_client, known_nodes=[before])
        if not out:
            return dict(status='failed', message='这次没能整理出改法，你写的那句话已保留，请重试')
        from app.schemas.decision_choice import canonical_choices
        new_node = canonical_choices(dict(node=out['node']), before['inputs'])['node']
        if old_node.get('group'):
            new_node['group'] = old_node['group']
        if new_node.get('id') != old_node.get('id'):
            raise forms.AuthoringFormError('助手改动超出了这一部分，请重新说明')
        if part and any(not key.startswith(part['prefix']) for key in chunks.walk_ids(new_node)):
            raise forms.AuthoringFormError('助手改动超出了这一部分，请重新说明')
        remove_manual = set(out.get('remove_manual', []))
        if not remove_manual <= {node['id'] for node in scoped['manual']}:
            raise forms.AuthoringFormError('助手改动超出了这一部分，请重新说明')
        after = deepcopy(base)
        selected = nodes(after)[target_id]
        selected.clear()
        selected.update(deepcopy(new_node))
        after['manual'] = [node for node in after['manual'] if node['id'] not in remove_manual]
        try:
            after = data(after)
        except ValueError as exc:
            raise forms.AuthoringFormError('助手改法不符合这一条评分办法的格式，请重新说明') from exc
        return after
    after = deepcopy(before)
    for target in targets:
        if target not in nodes(after):  # A previous change removed this scoped manual placeholder.
            continue
        after = change_one(after, target)
        if after.get('status') == 'failed':
            return after
    current(conn, form_draft_id, user_id, expected_revision)
    if question_id:
        # An answer may change rules, never rewrite where an existing rule came from.
        _restore_basis(after, before)
    unchanged = bool(question_id and _executable(after) == _executable(before))
    if unchanged:
        after = deepcopy(before)
    removed = [node['id'] for node in before['manual'] if node['id'] not in nodes(after)]
    compared = list(dict.fromkeys([*targets, *removed]))
    result = dict(status='done', revision=expected_revision, target_id=target_id, instruction=instruction,
                  question_id=question_id, unchanged=unchanged, decision=after, validation=validate(after),
                  before=[line for target in compared for line in describe_node(nodes(before)[target], before)],
                  after=[line for target in compared if target in nodes(after)
                         for line in describe_node(nodes(after)[target], after)], affected_examples=None)
    result['assist'] = remember(conn, form_draft_id=form_draft_id, user_id=user_id, revision=expected_revision,
                                key='decision_proposal', value=result)
    return result


def cancel_proposal(conn, *, form_draft_id, expected_revision, user_id, is_admin=False):
    # The assist store locks the row and checks the revision in that same lock.
    current(conn, form_draft_id, user_id, expected_revision)
    def change(assist, row):
        if row['revision'] != expected_revision:
            raise forms.AuthoringFormError(CONFLICT, 409)
        assist.pop('decision_proposal', None)
    store._update(conn, form_draft_id, user_id, change)
    return forms.get_form(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin)


def answer(conn, *, form_draft_id, question_id, expected_revision, answer, user_id, is_admin=False, llm_client=None):
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    q = next((q for q in form.questions if q.id == question_id), None)
    if not q:
        raise forms.AuthoringFormError('找不到这个规则问题', 404)
    if unchanged_answer(q, answer, data(form.decision)):
        updated = [item.model_copy(update=dict(status='answered', answer=answer)) if item.id == q.id else item for item in form.questions]
        return dict(status='applied', draft=save(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            decision=form.decision, questions=updated, user_id=user_id, is_admin=is_admin))
    if q.id == policy.GLOBAL_MISSING_ID and answer in (policy.LOWEST, policy.MANUAL):
        decision = data(form.decision)
        policy.apply_missing_policy(decision, dict(action='minimum' if answer == policy.LOWEST else 'manual',
            basis=dict(author_text=answer)))
        updated = [item.model_copy(update=dict(status='answered', answer=answer)) if item.id == q.id else item for item in form.questions]
        return dict(status='applied', draft=save(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            decision=Decision.model_validate(decision), questions=updated, user_id=user_id, is_admin=is_admin))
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
        questions, _ = questions_for(decision, questions, assistant.assemble_body(form),
                                    previous=data(form.decision) if form.decision else None)
    changed = set((row.get('assist_json') or {}).get('decision_edited_ids') or [])
    if decision and form.decision:
        before = nodes(data(form.decision))
        changed.update(key for key, node in nodes(data(decision)).items() if before.get(key) != node)
    # Clear the settled suggestion in the same revision-CAS transaction as the form.
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    if row['revision'] != expected_revision:
        raise forms.AuthoringFormError(CONFLICT, 409)
    assist = deepcopy(row.get('assist_json') or {})
    assist['decision_edited_ids'] = sorted(changed)
    assist.pop('decision_proposal', None)
    from psycopg.types.json import Jsonb
    conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                 (Jsonb(assist), form_draft_id))
    return forms.save_decision(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                               decision=decision, questions=questions, user_id=user_id, is_admin=is_admin)


def describe_condition(condition, decision):
    lookup = nodes(decision)
    def operand(value, related=None):
        if 'ref' in value:
            return reference_label(value['ref'], decision)
        literal = value.get('literal')
        definition = lookup.get(related, {})
        def scalar(raw):
            from app.schemas.decision_choice import choice_id
            if definition.get('options'):
                try:
                    selected = choice_id(definition, raw)
                    return next(o['label'] for o in definition['options'] if o['id'] == selected)
                except ValueError:
                    pass
            return ('是' if raw else '否') if isinstance(raw, bool) else str(raw)
        return '、'.join(scalar(v) for v in literal) if isinstance(literal, list) else scalar(literal)
    if 'all' in condition or 'any' in condition:
        key = 'all' if 'all' in condition else 'any'
        return ('，并且' if key == 'all' else '，或者').join(describe_condition(c, decision) for c in condition[key])
    if 'not' in condition:
        return '不符合以下情况：' + describe_condition(condition['not'], decision)
    if 'state_is' in condition:
        states = dict(value='已有资料', absent='确认没有', incomplete='资料不足', unreadable='看不清', conflict='原文互相矛盾')
        return lookup.get(condition['state_is'], {}).get('label', '这项资料') + states[condition['status']]
    op = dict(eq='为', ne='不是', lt='不足', lte='不超过', gt='超过', gte='达到或超过', **{'in': '属于'})
    left = operand(condition['left'], condition['right'].get('ref'))
    right = operand(condition['right'], condition['left'].get('ref'))
    if condition['op'] in ('eq', 'ne') and right in ('是', '否'):
        yes = (condition['op'] == 'eq') == (right == '是')
        if '是否' in left:
            return f"{left}：{'是' if yes else '否'}"
        return left if yes else '不是' + left
    return left + op[condition['op']] + right


def reference_label(ref, decision):
    lookup = nodes(decision)
    if ref in lookup:
        return lookup[ref].get('label', '已核对的内容')
    parent, _, field = str(ref).rpartition('.')
    if field == 'value' and lookup.get(parent, {}).get('type') == 'choice':
        return lookup[parent]['label'] + '得分'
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
        condition = describe_condition(node['when'], decision)
        c = node['when']
        equivalent = condition == node.get('label')
        if c.get('op') == 'eq':
            ref = c['left'].get('ref') or c['right'].get('ref')
            literal = c['right'].get('literal') if 'literal' in c['right'] else c['left'].get('literal')
            option = next((o for o in nodes(decision).get(ref, {}).get('options', []) if o['id'] == literal or type(o.get('value')) is type(literal) and o.get('value') == literal), None)
            equivalent = equivalent or option is not None and option['label'] == node.get('label')
            if isinstance(literal, bool):
                equivalent = equivalent or node.get('label') in (('是', '有', '符合') if literal else ('否', '没有', '不符合'))
        if not equivalent:
            text.append(condition)
    if 'value' in node:
        value = node['value']
        text.append('取 ' + reference_label(value['ref'], decision) + '的分' if isinstance(value, dict) else '得分：' + str(value))
    if 'result' in node:
        text.append('建议：' + next((o['label'] for o in decision['conclusion']['options'] if o['id'] == node['result']), '待人工判断'))
    for r in node.get('rows', []):
        text.append('；'.join(describe_node(r, decision)))
    if 'missing' in node:
        missing = node['missing']
        selected = next((o['label'] for o in node.get('options', []) if o['id'] == missing.get('value')), str(missing.get('value')))
        text.append('找不到判断依据时：' + ('待人工判断' if missing['action'] == 'unknown' else '按已确认标准使用 ' + selected))
    if node.get('op') == 'sum':
        text.append('从 ' + str(node.get('init', 0)) + ' 开始，' + '；'.join(
            (reference_label(t['ref'], decision) if t.get('ref') else str(t.get('literal', '得分'))) + '，按 ' + str(t.get('weight', 1)) + ' 倍计入' for t in node['terms']))
        if node.get('max') is not None:
            text.append('最高 ' + str(node['max']))
        if node.get('min') is not None:
            text.append('最低 ' + str(node['min']))
    if node.get('op') == 'ratio':
        def amount(operand):
            return reference_label(operand['ref'], decision) if 'ref' in operand else str(operand['literal'])
        unit = ' ' + node['unit'] if node.get('unit') else ''
        text.append(amount(node['numerator']) + ' ÷ ' + amount(node['denominator']) + ' × ' + str(node.get('scale', 1)))
        if node.get('max') is not None:
            text.append('最高 ' + str(node['max']) + unit)
        if node.get('min') is not None:
            text.append('最低 ' + str(node['min']) + unit)
        if node.get('round') is not None:
            text.append('先截取上下限，再四舍五入保留 ' + str(node['round']) + ' 位小数')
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
    for key, label in [('quote', '标准原文'), ('author_text', '你的原话')]:
        if (node.get('basis') or {}).get(key):
            text.append(label + '：' + node['basis'][key])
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
    ratios = ['；'.join(describe_node(n, d)) + '；本次结果 ' + (str(result['calculations'][n['id']]) if result['calculations'][n['id']] is not None else '待人工判断')
              for n in d['calculations'] if n['op'] == 'ratio']
    if ratios:
        result['explanation'] += '；' + '；'.join(ratios)
    defaults = []
    for step in result['trace']:
        if step.get('step') == 'default':
            node = nodes(d).get(step['id'], {})
            value = next((o['label'] for o in node.get('options', []) if o['id'] == step['result']), str(step['result']))
            defaults.append(step['reason'] + '（证据不足），按已确认标准使用 ' + value)
    if defaults:
        result['explanation'] += '；' + '；'.join(dict.fromkeys(defaults))
    result['scores'] = [dict(label=n['label'], value=result['calculations'].get(n['id'])) for n in d['calculations']]
    return result
