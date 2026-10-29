"""Bounded source slices and deterministic composition for decision authoring."""
from copy import deepcopy
from decimal import Decimal
import re

MAX_PART_ITEMS = 3


def quoted(needle, haystack):
    """Verbatim apart from whitespace: table cells are joined by tabs/newlines that a quote may render differently."""
    if not needle:
        return False
    hay = re.sub(r'\s+', '', haystack or '')
    flat = re.sub(r'\s+', '', needle)
    if flat in hay:
        return True
    # An excerpt may skip text between whole sentences: every sentence must be verbatim, in source order.
    lines = [re.sub(r'\s+', '', line) for line in needle.splitlines()]
    pieces = [p for line in lines for p in re.split(r'(?<=[。；;!！?？])', line) if p]
    if len(pieces) < 2 or any(len(p.rstrip('。；;!！?？')) < 4 for p in pieces):
        return False
    at = 0
    for piece in pieces:
        found = hay.find(piece, at)
        if found < 0:
            found = hay.find(piece.rstrip('。；;!！?？'), at)
        if found < 0:
            return False
        at = found + len(piece.rstrip('。；;!！?？'))
    return True
MAX_PART_CHARS = 1800


def item_text(item, lines):
    start, end = item['start_line'], item['end_line']
    text = '\n'.join(lines[start - 1:end]) if 1 <= start <= end <= len(lines) else ''
    if not quoted(item['quote'], text):
        # Line numbers are a hint; a quote that starts on exactly one line fixes the position.
        width = max(0, end - start)
        found = [n for n in range(1, len(lines) + 1)
                 if quoted(item['quote'], '\n'.join(lines[n - 1:n + width]))
                 and not quoted(item['quote'], '\n'.join(lines[n:n + width]))]
        if len(found) != 1:
            raise ValueError(f"条目“{item['name']}”的引文不能定位到指定原文")
        item['start_line'], item['end_line'] = found[0], min(len(lines), found[0] + width)
        text = '\n'.join(lines[item['start_line'] - 1:item['end_line']])
    return text


def plan_parts(outline, standard):
    lines = standard.splitlines()
    prefixes = [s['prefix'] for s in outline['sections']]
    if any(p.startswith('global_') or 'global_'.startswith(p) for p in prefixes):
        raise ValueError('部分前缀不能占用全局规则前缀')
    if any(a.startswith(b) for i, a in enumerate(prefixes) for j, b in enumerate(prefixes) if i != j):
        raise ValueError('部分 id 前缀重复或包含其他前缀')
    result = []
    for section in outline['sections']:
        if section['name'] not in standard:
            raise ValueError('部分名称必须使用标准原章节或维度名')
        if section.get('basis') and (not quoted(section['basis'].get('quote'), standard) or section['basis'].get('author_text')):
            raise ValueError('章节满分依据必须逐字引用标准原文')
        chunks, items, texts = [], [], []
        for item in section['items']:
            text = item_text(item, lines)
            if len(text) > MAX_PART_CHARS:
                raise ValueError('单个条目的原文超过1800字，请将该条目进一步列成独立检查项')
            if items and (len(items) >= MAX_PART_ITEMS or sum(map(len, texts)) + len(text) > MAX_PART_CHARS):
                chunks.append((items, texts)); items, texts = [], []
            items.append(item); texts.append(text)
        chunks.append((items, texts))
        for index, (items, texts) in enumerate(chunks, 1):
            result.append(dict(prefix=section['prefix'] + f'b{index}_', section_prefix=section['prefix'],
                name=section['name'],
                items=items, standard_text='\n'.join(dict.fromkeys(texts))))
    fill_outline_scores(outline, standard)
    return result


def fill_outline_scores(outline, standard):
    """Recover only a unique, verbatim section-heading score, never item scores."""
    for section in outline['sections']:
        if section.get('max_score') is not None:
            continue
        name = section['name']
        base = re.sub(r'\s*[（(]\s*\d+(?:\.\d+)?\s*[)）]\s*$', '', name).strip()
        if not base:
            continue
        pattern = r'(?<!\w)' + re.escape(base) + r'\s*[（(]\s*(\d+(?:\.\d+)?)\s*[)）]'
        candidates = {}
        for text in [name, (section.get('basis') or {}).get('quote'), *[item['quote'] for item in section['items']]]:
            if not quoted(text, standard):
                continue
            for match in re.finditer(pattern, text):
                candidates[Decimal(match[1])] = match[0]
        if len(candidates) == 1:
            score, quote = next(iter(candidates.items()))
            section['max_score'] = int(score) if score == int(score) else float(score)
            section['basis'] = dict(quote=quote)
    fill_total_max(outline)


def fill_total_max(outline):
    scores = [s.get('max_score') for s in outline['sections']]
    if (outline['total'].get('max') is None and scores and all(s is not None for s in scores)
            and sum(Decimal(str(s)) for s in scores) == 100):
        outline['total']['max'] = 100


def split_part(part, standard):
    """A part whose answer did not fit is redrafted one item at a time (same section subtotal)."""
    lines = standard.splitlines()
    return [dict(part, prefix=part['prefix'] + f's{index}_', items=[item],
                 name=part['name'] + f'·{item["name"]}', standard_text=item_text(item, lines))
            for index, item in enumerate(part['items'], 1)]


def walk_ids(value):
    if isinstance(value, dict):
        if 'id' in value:
            yield value['id']
        for child in value.values():
            yield from walk_ids(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_ids(child)


def references(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ('ref', 'state_is', 'each', 'of') and isinstance(child, str):
                yield child
            elif key == 'refs':
                yield from child
            else:
                yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def quotes(value, field='quote'):
    if isinstance(value, dict):
        if 'basis' in value:
            yield (value.get('basis') or {}).get(field)
        for key, child in value.items():
            if key not in ('literal', 'value', 'basis'):
                yield from quotes(child, field)
    elif isinstance(value, list):
        for child in value:
            yield from quotes(child, field)


def attribute_quotes(value, standard, author_text, message):
    """A basis quotes either the chosen standard or the author's own words (本院口径).

    Author words move to basis.author_text so the two origins stay distinguishable;
    a quote found in neither is fabricated and rejected.
    """
    if isinstance(value, dict):
        if 'question' in value:
            return
        if 'id' in value:
            basis = value.get('basis') or {}
            quote = basis.get('quote')
            if basis.get('author_text') and not quoted(basis['author_text'], author_text):
                raise ValueError(f"{message}（“{value['id']}”的引文“{basis['author_text'][:40]}”不在原话中）")
            if quote and not quoted(quote, standard):
                if not quoted(quote, author_text):
                    raise ValueError(f"{message}（“{value['id']}”的引文“{quote[:40]}”在原文和原话中都找不到）")
                basis.pop('quote')
                basis['author_text'] = quote
            elif not quote and not basis.get('author_text'):
                raise ValueError(f"{message}（“{value['id']}”没有引文）")
        missing = value.get('missing')
        if isinstance(missing, dict) and missing.get('basis'):
            attribute_quotes(dict(id='_missing', basis=missing['basis']), standard, author_text, message)
        # Options need no separate basis; literals/values are arbitrary JSON, not rules.
        for option in value.get('options', []):
            if isinstance(option, dict) and option.get('basis'):
                attribute_quotes(option, standard, author_text, message)
        for key in ('inputs', 'calculations', 'checks', 'manual', 'rows', 'items', 'total', 'subtotal', 'node', 'conclusion'):
            attribute_quotes(value.get(key), standard, author_text, message)
    elif isinstance(value, list):
        for child in value:
            attribute_quotes(child, standard, author_text, message)


def score_refs(out, global_inputs=()):
    """A sum over a choice whose options are all numbers means the chosen option's score."""
    choices = {node['id'] for node in list(out.get('inputs', [])) + list(global_inputs)
               if node.get('type') == 'choice' and node.get('options')
               and all(isinstance(o.get('value'), (int, float)) and not isinstance(o.get('value'), bool) for o in node['options'])}
    for node in list(out.get('calculations', [])) + [out.get('subtotal') or {}]:
        if node.get('op') == 'sum':
            for term in node.get('terms', []):
                if isinstance(term, dict) and term.get('ref') in choices:
                    term['ref'] += '.value'


def plain_subtotal(out, global_inputs=()):
    """Discard only provably redundant transport clamps, never business limits."""
    from app.services.decision_rules.validator import _range
    from app.schemas.decision import Sum
    subtotal = deepcopy(out['subtotal'])
    limits = {k: subtotal.pop(k) for k in ('min', 'max') if subtotal.get(k) is not None}
    if not limits:
        return subtotal
    lookup = {n['id']: deepcopy(n) for n in [*global_inputs, *out['inputs'], *out['calculations'], *out['checks']]}
    # Boolean sum terms contribute 0/1; option identities use their numeric score.
    for node in lookup.values():
        if node.get('type') == 'boolean':
            node.update(type='number', domain=dict(min=0, max=1, integer=True))
    try:
        expanded = Sum.model_validate(subtotal).model_dump(mode='json', exclude_none=True)
        lo, hi, _ = _range(expanded, lookup)
        if ('min' not in limits or lo is not None and lo >= Decimal(str(limits['min']))) and ('max' not in limits or hi is not None and hi <= Decimal(str(limits['max']))):
            return subtotal
    except (TypeError, ValueError, KeyError):
        pass
    raise ValueError('分块小计只加条目得分；请将有效上下限放在对应条目的计算中')


def check_part(out, part, global_inputs=(), author_text=''):
    prefix = part['prefix']
    # The subtotal only adds this part's items; its basis is the part's own heading, set by the host.
    if isinstance(out.get('subtotal'), dict):
        out['subtotal']['basis'] = dict(quote=part['items'][0]['quote'])
    score_refs(out, global_inputs)
    if out['item_names'] != [item['name'] for item in part['items']]:
        raise ValueError('本部分的条目没有逐一完整整理')
    used_globals = {ref.split('.')[0] for ref in references(out)} & {n['id'] for n in global_inputs}
    if len(out['inputs']) + len(out['checks']) + len(used_globals) < len(part['items']):
        raise ValueError('每个条目至少需要一个选档输入或检查')
    ids = list(walk_ids(out))
    if any(not key.startswith(prefix) for key in ids) or len(ids) != len(set(ids)):
        raise ValueError('部分 id 前缀越界或冲突')
    if out['subtotal']['id'] != prefix + 'subtotal':
        raise ValueError('部分小计 id 必须是分配前缀加 subtotal')
    allowed_refs = set(ids) | {node['id'] for node in global_inputs}
    if any(ref.split('.')[0] not in allowed_refs for ref in references(out)):
        raise ValueError('本部分引用了其他部分或不存在的规则')
    if any(ref == out['subtotal']['id'] for ref in references({k: out[k] for k in ('inputs', 'calculations', 'checks')})):
        raise ValueError('条目不能依赖分块小计；请直接引用条目得分')
    plain_subtotal(out, global_inputs)
    attribute_quotes(out, part['standard_text'], author_text, '每条评分办法必须逐字引用本部分原文或你的原话')
    targets = set()
    for node in out['inputs'] + out['calculations'] + out['checks'] + [out['subtotal']]:
        targets.add(node['id'])
        targets.update(row['id'] for row in node.get('rows', []))
        targets.update(node['id'] + '.' + field['id'] for field in node.get('items', []))
    if any(target not in targets for q in out['questions']
           for target in [q.get('rule_id'), *q.get('related_rule_ids', [])]):
        raise ValueError('本部分问题必须指向本部分实际节点')


def assemble(outline, parts, results):
    decision = dict(schema_version='decision/v1', title=outline['title'], inputs=deepcopy(outline['inputs']),
                    calculations=[], checks=[], manual=deepcopy(outline['manual']), conclusion=deepcopy(outline['conclusion']))
    pending = deepcopy(outline['questions'])
    sections = {s['prefix']: s for s in outline['sections']}
    subtotal_owners = {results[p['prefix']]['subtotal']['id']: p['section_prefix'] + 'subtotal' for p in parts}
    for part in parts:
        result = results[part['prefix']]
        group = sections[part['section_prefix']]['name']
        for key in ('inputs', 'calculations', 'checks'):
            for node in deepcopy(result[key]):
                node['group'] = group
                decision[key].append(node)
        for question in deepcopy(result['questions']):
            for key in ('rule_id', 'path'):
                if question.get(key) in subtotal_owners:
                    question[key] = subtotal_owners[question[key]]
            question['related_rule_ids'] = list(dict.fromkeys(subtotal_owners.get(t, t) for t in question.get('related_rule_ids', [])))
            pending.append(question)
    for section in outline['sections']:
        members = [plain_subtotal(results[p['prefix']], outline['inputs']) for p in parts if p['section_prefix'] == section['prefix']]
        # Chunk subtotals are transport envelopes, not business rules. Keep all
        # real item ids stable, including weighted deductions and fixed offsets.
        subtotal = dict(id=section['prefix'] + 'subtotal', label=section['name'] + '小计', group=section['name'],
                        op='sum', terms=[deepcopy(t) for m in members for t in ([dict(literal=m['init'])] if m.get('init', 0) else []) + m['terms']],
                        init=0,
                        basis=deepcopy(section.get('basis') or dict(quote=section['items'][0]['quote'])))
        if section.get('max_score') is not None:
            subtotal['max'] = section['max_score']
        if section.get('max_deduction') is not None:
            subtotal['min'] = -section['max_deduction']
            subtotal.pop('max', None)
        decision['calculations'].append(subtotal)
    fill_total_max(outline)
    total = deepcopy(outline['total'])
    total['terms'] = [dict(ref=s['prefix'] + 'subtotal') for s in outline['sections']]
    decision['calculations'].append(total)
    ids = list(walk_ids(decision))
    if len(ids) != len(set(ids)):
        raise ValueError('全局和部分 id 冲突，请重新整理大纲')
    merge_shared_inputs(decision, pending)
    return decision, pending


def merge_shared_inputs(decision, questions):
    """Exact semantics only. Keep the first id (globals first, then source order).

    Display/provenance may differ between chapters. Constraints/defaults must
    agree; without an explicit meaning, instructions must agree as well.
    """
    import json
    seen, aliases, inputs = {}, {}, []
    for node in decision['inputs']:
        signature = {k: v for k, v in node.items() if k not in ('id', 'group', 'basis', 'instruction')}
        if not node.get('meaning'):
            signature['instruction'] = node.get('instruction')
        key = json.dumps(signature, sort_keys=True, ensure_ascii=False)
        if key in seen:
            prior = seen[key]
            aliases[node['id']] = prior['id']
            if prior.get('group') != node.get('group'):
                prior.pop('group', None)
        else:
            seen[key] = node
            inputs.append(node)
    decision['inputs'] = inputs

    def ref(value):
        root, dot, tail = value.partition('.')
        return aliases.get(root, root) + (dot + tail if dot else '')

    def rewrite(value):
        if isinstance(value, list):
            for child in value:
                rewrite(child)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key in ('ref', 'state_is', 'each', 'of', 'rule_id', 'path') and isinstance(child, str):
                    value[key] = ref(child)
                elif key in ('refs', 'related_rule_ids'):
                    value[key] = list(dict.fromkeys(ref(r) for r in child))
                elif key not in ('literal', 'value', 'basis', 'options'):
                    rewrite(child)
                elif key == 'value' and isinstance(child, dict) and set(child) == {'ref'}:
                    rewrite(child)
    rewrite(decision)
    rewrite(questions)


class LocalRuleError(ValueError):
    pass


def value_condition_errors(out, global_inputs=()):
    """Drafting mistake only: availability is not an affirmative answer."""
    inputs = {n['id']: n for n in [*global_inputs, *out.get('inputs', [])]}
    def states(condition):
        if 'state_is' in condition:
            yield condition
        for key in ('all', 'any'):
            for child in condition.get(key, []):
                yield from states(child)
        if 'not' in condition:
            yield from states(condition['not'])
    errors = []
    for row in [*out.get('manual', []), *out.get('conclusion', {}).get('rows', [])]:
        for condition in states(row['when']):
            node = inputs.get(condition['state_is'])
            if condition['status'] == 'value' and node and node.get('type') in ('boolean', 'choice'):
                errors.append(dict(code='state_value', id=row['id'], message=
                    f"‘{node['label']}’有资料就转人工，回答‘否’也会触发；判断是否发生请写 等于 是"))
    return errors


def local_validation(out, global_inputs=(), *, outline=False):
    """Use the real validator with declared globals as stubs, no other part's rules."""
    from app.services.decision_rules import validate
    if outline:
        # The total is not computed yet. Prove global conditions against its
        # declared numeric domain, not the placeholder sum(0).
        total = out['total']
        probe = dict(schema_version='decision/v1', title=out['title'],
            inputs=deepcopy(out['inputs']) + [dict(id=total['id'], label=total['label'],
                type='number', instruction='各部分拼装后的总分',
                domain={k: total[k] for k in ('min', 'max') if k in total})],
            calculations=[], checks=[], manual=out['manual'], conclusion=out['conclusion'])
        own_ids = set(walk_ids(probe)) | {'conclusion', 'decision'}
    else:
        probe = dict(schema_version='decision/v1', title='部分自检',
            inputs=deepcopy(list(global_inputs)) + deepcopy(out['inputs']),
            calculations=deepcopy(out['calculations']) + [deepcopy(out['subtotal'])],
            checks=deepcopy(out['checks']), manual=[], conclusion=dict(label='自检占位',
                options=[dict(id='host_probe_option', label='占位')], mode='disjoint',
                rows=[dict(id='host_probe_row', label='占位', when=dict(op='eq',
                    left=dict(literal=True), right=dict(literal=True)), result='host_probe_option')]))
        own_ids = set(walk_ids(out)) | {'decision'}
    report = validate(probe)
    errors = [e for e in report['errors'] if e['id'] in own_ids]
    errors.extend(value_condition_errors(out, global_inputs))
    if outline:
        original = dict(probe, inputs=out['inputs'], calculations=[out['total']])
        static = validate(original)['errors']
        errors.extend(e for e in static if e['code'] in ('state_type', 'reference', 'type', 'unit', 'cycle', 'default_type', 'conclusion_option') and e not in errors)
    # An explicitly raised business boundary remains an author decision. It is
    # never an escape hatch for type/reference/schema/default errors.
    business_targets = {target for q in out['questions'] if q.get('kind', 'business') == 'business'
                        for target in [q.get('rule_id') or q.get('path'), *q.get('related_rule_ids', [])]}
    errors = [e for e in errors if not (e['code'] in ('gap', 'overlap') and
        (e['id'] in business_targets or outline and e['id'] == 'conclusion' and 'global_total' in business_targets))]
    return errors


def require_local_valid(out, global_inputs=(), *, outline=False):
    errors = local_validation(out, global_inputs, outline=outline)
    if errors:
        lines = list(dict.fromkeys(f"{e['id']}：{e['message']}" for e in errors))[:6]
        raise LocalRuleError('\n'.join(line[:220] for line in lines))
