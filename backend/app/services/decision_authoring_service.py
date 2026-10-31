"""Deterministic rule editing, package import and calculation. No model authoring."""
from copy import deepcopy

from pydantic import ValidationError
from psycopg.types.json import Jsonb

from app.schemas.authoring_form import AuthoringFormInput, parse_form
from app.schemas.decision import Decision
from app.core.database import utc_now_iso
from app.services import authoring_assist_store as store
from app.services import authoring_form_service as forms
from app.services.decision_rules import validate, execute
from app.services.decision_rules.common import data

CONFLICT = '内容刚有修改，请按最新内容重新整理'


def current(conn, form_draft_id, user_id, expected_revision):
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError(CONFLICT, 409)
    form = parse_form(row['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise forms.AuthoringFormError('请在对应能力中整理评分规则')
    return row, form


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


def save(conn, *, form_draft_id, expected_revision, decision, questions, user_id, is_admin=False):
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    _, form = current(conn, form_draft_id, user_id, expected_revision)
    changed = set((row.get('assist_json') or {}).get('decision_edited_ids') or [])
    if decision and form.decision:
        before = nodes(data(form.decision))
        changed.update(key for key, node in nodes(data(decision)).items() if before.get(key) != node)
    assist = deepcopy(row.get('assist_json') or {})
    assist['decision_edited_ids'] = sorted(changed)
    conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                 (Jsonb(assist), form_draft_id))
    return forms.save_decision(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                               decision=decision, questions=questions, user_id=user_id, is_admin=is_admin)


def import_package(conn, *, form_draft_id, expected_revision, package, user_id, confirmed_replace=False, is_admin=False):
    # Hold the same owner/revision lock through validation, metadata and the normal save.
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    _, form = current(conn, form_draft_id, user_id, expected_revision)
    if form.decision and not confirmed_replace:
        raise forms.AuthoringFormError('已有评分规则，请确认替换后再上传', 409)
    raw = deepcopy(package)
    metadata = raw.pop('metadata', {})
    try:
        decision = Decision.model_validate(raw)
    except ValidationError as exc:
        labels = {'missing': '缺少必填内容', 'extra_forbidden': '有不支持的字段',
                  'literal_error': '版本或类型不受支持', 'union_tag_invalid': '规则类型不受支持'}
        errors = ['.'.join(map(str, e['loc'])) + '：' + labels.get(e['type'], '内容格式或取值不符合规则要求')
                  for e in exc.errors(include_input=False)[:8]]
        raise forms.AuthoringFormError('规则包格式不正确，请开发人员修正：' + '；'.join(errors)[:160]) from exc
    report = validate(decision)
    if not report['valid']:
        raise forms.AuthoringFormError('规则包校验未通过，请开发人员修正：' +
            '；'.join(e['message'] for e in report['errors'][:8])[:160])
    assist = deepcopy(row.get('assist_json') or {})
    assist.pop('decision_package_wait', None)
    assist['decision_package'] = dict(revision=expected_revision + 1, imported_at=utc_now_iso(), metadata=metadata)
    conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                 (Jsonb(assist), form_draft_id))
    return save(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                decision=decision, questions=[], user_id=user_id, is_admin=is_admin)


def wait_for_package(conn, *, form_draft_id, expected_revision, user_id, is_admin=False, downloaded=False):
    def change(assist, row):
        current(conn, form_draft_id, user_id, expected_revision)
        assist['decision_package_wait'] = dict(revision=expected_revision, at=utc_now_iso(), stale=False)
        if downloaded:
            assist['decision_package_wait']['downloaded'] = True
    store._update(conn, form_draft_id, user_id, change)
    return forms.get_form(conn, form_draft_id=form_draft_id, user_id=user_id)


def request_package_preview(conn, *, form_draft_id, expected_revision, user_id, is_admin=False):
    from app.services.decision_request_export import project_files
    from app.services.library_file_service import get_file_or_raise
    row, form = current(conn, form_draft_id, user_id, expected_revision)
    names = []
    if form.decision:
        d = data(form.decision)
        names = [n['label'] for key in ('inputs', 'calculations', 'checks', 'manual') for n in d[key]]
    standards = []
    for fid in form.basis_file_ids:
        try:
            f = get_file_or_raise(conn, file_id=fid, user_id=user_id, is_admin=is_admin)
        except ValueError as exc:
            raise forms.AuthoringFormError('资料权限已变化，请重新选择资料', 403) from exc
        standards.append(dict(file_id=fid, title=f['original_name'], sha256=f['file_sha256']))
    requirement = '\n\n'.join(f'{label}\n{getattr(form, key)}' for key, label in (
        ('purpose', '需求描述'), ('input', '输入要求'), ('checks', '判断要求'),
        ('steps', '处理要求'), ('output', '输出要求'), ('basis', '依据说明')))
    return dict(revision=row['revision'], files=project_files(requirement=requirement,
                author_notes=form.notes, item_names=names), standards=standards)


def download_request_package(conn, *, files, standards, privacy_confirmed, **kwargs):
    from app.services.decision_request_export import archive
    # Lock revision through ACL check and projection; never reuse a stale preview.
    forms._owned(conn, kwargs['form_draft_id'], kwargs['user_id'], for_update=True)
    preview = request_package_preview(conn, **kwargs)
    available = {s['file_id']: s for s in preview['standards']}
    selected = []
    for s in standards:
        if s['file_id'] not in available or available[s['file_id']]['sha256'] != s['sha256']:
            raise forms.AuthoringFormError('资料已变化，请重新预览申请文件', 409)
        selected.append(dict(available[s['file_id']], public_source=s['public_source']))
    if privacy_confirmed is not True or not (files or selected):
        raise forms.AuthoringFormError('请逐文件核对并确认不含私密信息', 422)
    try:
        result = archive(revision=preview['revision'], files=files, standards=selected)
    except ValueError as exc:
        raise forms.AuthoringFormError(str(exc), 422) from exc
    wait_for_package(conn, downloaded=True, **kwargs)
    return result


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
