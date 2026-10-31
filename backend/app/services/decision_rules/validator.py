"""Bounded mechanical proofs over declared domains, not clinical validation."""
from __future__ import annotations

import itertools
import math
from decimal import Decimal

from pydantic import ValidationError

from .common import (MAX_COMBINATIONS, MAX_DEPTH, MAX_INPUTS, MAX_NODES, MAX_ROWS,
                     complexity, data, definitions, dependency_order, deterministic_decimal,
                     option_values, parse_datetime, references)


@deterministic_decimal
def validate(decision):
    """Return {valid, errors, hints}; every issue has code, id, path, message.

    Numeric comparisons against literals partition each variable into singleton
    endpoints and open intervals. Cartesian enumeration is an exact table proof
    only for independent scalar variables inside the configured budget.
    """
    errors, hints = [], []

    def issue(code, node_id, message, *, path=None, hint=False, **extra):
        (hints if hint else errors).append(dict(code=code, id=node_id,
            path=path or node_id, message=message, **extra))

    if complexity(decision.model_dump(by_alias=True, exclude_none=True) if hasattr(decision, 'model_dump') else decision) > MAX_NODES:
        issue('limit', 'decision', f'规则过大或嵌套过深；最多 {MAX_NODES} 个节点、{MAX_DEPTH} 层')
        return dict(valid=False, errors=errors, hints=hints)
    try:
        d = data(decision)
    except (ValidationError, ValueError, TypeError) as exc:
        if isinstance(exc, ValidationError):
            for e in exc.errors(include_input=False, include_url=False):
                node_id, path = _schema_location(decision, e['loc'])
                field = str(e['loc'][-1]) if e['loc'] else '规则'
                messages = {'missing': f'请补上必填内容“{field}”',
                    'extra_forbidden': f'多写了不支持的内容“{field}”',
                    'literal_error': f'“{field}”的值不在允许选项里',
                    'union_tag_invalid': '输入类型或计算方式不在支持范围内',
                    'union_tag_not_found': '请写明输入类型或计算方式',
                    'value_error': e['msg'].removeprefix('Value error, ')}
                message = messages.get(e['type'], f'“{field}”的格式、类型或取值范围不符合要求')
                issue('schema', node_id, message, path=path)
        else:
            issue('schema', 'decision', '规则必须是 decision/v1 的完整对象')
        return dict(valid=False, errors=errors, hints=hints)

    seen = set()

    def unique(items, scope=''):
        local = set()
        for item in items:
            key = scope + item['id']
            if key in seen or item['id'] in local:
                issue('duplicate_id', key, f'标识“{key}”重复，请换一个名字')
            seen.add(key)
            local.add(item['id'])

    for section in ('inputs', 'calculations', 'checks', 'manual'):
        unique(d[section])
    unique(d['conclusion']['rows'])
    unique(d['conclusion']['options'], 'option.')
    for item in d['inputs']:
        unique(item.get('items', []), item['id'] + '.')
        unique(item.get('options', []), item['id'] + '.option.')
        for child in item.get('items', []):
            unique(child.get('options', []), item['id'] + '.' + child['id'] + '.option.')
    for calc in d['calculations']:
        unique(calc.get('rows', []))
    size = sum(1 + len(i.get('items', [])) for i in d['inputs'])
    rows = len(d['conclusion']['rows']) + sum(len(c.get('rows', [])) for c in d['calculations'])
    if size > MAX_INPUTS or rows > MAX_ROWS or len(seen) > MAX_NODES:
        issue('limit', 'decision', f'规则超过规模上限：输入含子字段最多 {MAX_INPUTS} 项，条件合计最多 {MAX_ROWS} 条')
    nodes = definitions(d)
    inputs = {i['id']: i for i in d['inputs']}
    checks = {i['id'] for i in d['checks']}

    def lookup(ref, scope=None):
        root, *tail = ref.split('.')
        node = nodes.get(root)
        if node is None:
            return None
        if root in checks:
            if tail == ['hit']:
                return dict(type='boolean')
            if len(tail) == 1 and tail[0] in ('hit_count', 'unknown_count'):
                return dict(type='number', domain=dict(min=0, integer=True))
            return None
        if tail:
            if node.get('type') == 'choice' and tail == ['value']:
                scores = [o.get('value') for o in node['options']]
                if all(type(v) in (int, float) for v in scores):
                    return dict(type='number', domain=dict(min=min(scores), max=max(scores)), _choice_scores=scores)
                return None
            if node.get('type') == 'events' and scope == root and len(tail) == 1:
                return next((x for x in node['items'] if x['id'] == tail[0]), None)
            return None
        if node.get('each') and node['each'] != scope:
            return None
        return node

    def typ(node):
        if node is None:
            return 'invalid'
        return node.get('type', 'number')

    def primitive(value):
        if isinstance(value, bool):
            return 'boolean'
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return 'number'
        if isinstance(value, str):
            return 'choice'
        if isinstance(value, list):
            return 'list'
        return 'invalid'

    def accepts(node, value):
        kind = typ(node)
        if kind == 'choice':
            return any(isinstance(value, bool) == isinstance(v, bool) and value == v for v in option_values(node))
        if kind == 'number':
            if primitive(value) != 'number' or (isinstance(value, float) and not math.isfinite(value)):
                return False
            dom = node.get('domain', {})
            return ((not dom.get('integer') or value % 1 == 0)
                    and (dom.get('min') is None or value >= dom['min'])
                    and (dom.get('max') is None or value <= dom['max']))
        if kind == 'events':
            return value == []  # only an explicitly empty list is a safe default
        if kind == 'datetime':
            return parse_datetime(value) is not None
        return primitive(value) == kind

    for item in d['inputs']:
        for field in [item] + item.get('items', []):
            vals = [o.get('value') for o in field.get('options', []) if o.get('value') is not None]
            if any(isinstance(v, (list, dict)) for v in vals):
                issue('type', field['id'], '选项值必须是文字、数值或是否，不能是复杂对象')
            missing = field['missing']
            if missing['action'] == 'use_value' and not accepts(field, missing['value']):
                issue('default_type', field['id'], '资料不足时使用的默认值不符合这项的类型、选项或数值范围')

    def condition(c, owner, scope):
        if 'all' in c or 'any' in c:
            for child in c.get('all', c.get('any', [])):
                condition(child, owner, scope)
        elif 'not' in c:
            condition(c['not'], owner, scope)
        elif 'state_is' in c:
            ref = c['state_is']
            if ref.split('.')[0] not in inputs or lookup(ref, scope) is None:
                issue('state_type', owner, f'状态判断“{ref}”必须引用当前范围内的一项原始资料；要表示“有某情况就交人工”，请声明一个是否输入并用比较条件判断它，计算结果未知时平台会自动转人工')
            elif typ(lookup(ref, scope)) == 'text' and c['status'] not in ('value', 'incomplete'):
                issue('state_type', owner, '文字输入只允许检查已填写（value）或未填写（incomplete）')
        else:
            left, right = c['left'], c['right']
            ln = lookup(left['ref'], scope) if 'ref' in left else None
            rn = lookup(right['ref'], scope) if 'ref' in right else None
            lt = typ(ln) if 'ref' in left else primitive(left['literal'])
            rt = typ(rn) if 'ref' in right else primitive(right['literal'])
            if 'text' in (lt, rt):
                issue('type', owner, '文字输入只能用 state_is 检查已填写或未填写，不能参与比较或计分')
            if lt == 'datetime' or rt == 'datetime':
                issue('type', owner, '时间比较请先计算时间差，再比较数值')
            # Choice domains may contain numeric/boolean ids; literal membership is checked below.
            if c['op'] == 'in':
                if lt not in ('choice', 'number', 'boolean'):
                    issue('type', owner, '“属于这些选项”左侧必须是一个数值、选项或是否值')
                if rt != 'list':
                    issue('type', owner, '“属于这些选项”右侧必须写一个常数列表')
                elif ln and typ(ln) != 'choice' and any(primitive(v) != lt for v in right['literal']):
                    issue('type', owner, '选项列表中的值和左侧资料类型不一致')
            elif c['op'] in ('lt', 'lte', 'gt', 'gte'):
                if lt != 'number' or rt != 'number':
                    issue('type', owner, '大小比较的两边必须都是数值；时间请先算时间差')
            else:
                def kinds(schema, kind):
                    return {primitive(v) for v in option_values(schema)} if schema and typ(schema) == 'choice' else {kind}
                if not (kinds(ln, lt) & kinds(rn, rt)) or lt in ('events', 'invalid', 'list') or rt in ('events', 'invalid', 'list'):
                    issue('type', owner, '比较两边必须是类型一致的单个值')
            if ln and rn and ln.get('unit') != rn.get('unit'):
                issue('unit', owner, '比较两边的单位不一致，请先统一单位')
            for schema, other in ((ln, right), (rn, left)):
                if schema and typ(schema) == 'choice' and 'literal' in other:
                    values = other['literal'] if c['op'] == 'in' else [other['literal']]
                    if isinstance(values, list) and any(not accepts(schema, v) for v in values):
                        issue('type', owner, '条件中使用了这项资料没有声明的选项值')

    all_owners = d['calculations'] + d['checks'] + d['manual'] + d['conclusion']['rows']
    for node in all_owners:
        owner = node['id']
        scope = node.get('each', node.get('of'))
        if scope and inputs.get(scope, {}).get('type') != 'events':
            issue('type', owner, f'“{scope}”必须是一份事件列表')
        for ref in references(node):
            if lookup(ref, scope) is None:
                issue('reference', owner, f'找不到引用“{ref}”，或这项引用不在当前事件范围内')
        for c in ([node['when']] if 'when' in node else []) + [r['when'] for r in node.get('rows', [])]:
            condition(c, owner, scope)
        if node.get('where'):
            condition(node['where'], owner, scope)
        if node.get('op') == 'select':
            for row in node['rows']:
                value = row['value']
                if isinstance(value, dict):
                    target = lookup(value['ref'])
                    if typ(target) != 'number':
                        issue('type', owner, '按条件取分只能引用单个数值；选择题须用 .value 取分', path=row['id'] + '.value')
                    if target and target.get('unit') != node.get('unit'):
                        issue('unit', owner, '取分项的单位与结果单位不一致', path=row['id'] + '.value')
        if node.get('op') == 'sum':
            for term in node['terms']:
                if term.get('ref'):
                    target = lookup(term['ref'])
                    # A yes/no term counts its weight when true ("满足得 2 分"), 0 when false.
                    if typ(target) not in ('number', 'boolean'):
                        issue('type', owner, '求和只能引用单个数值或是否值；选择题用 .value 取分或先映射为数值')
                    if target and target.get('unit') and target.get('unit') != node.get('unit'):
                        issue('unit', owner, '求和项的单位与结果单位不一致')
            direct = {t['ref'] for t in node['terms'] if t.get('ref') and t['weight'] != 0}
            for selected in d['calculations']:
                if selected['op'] != 'select' or selected['id'] not in direct:
                    continue
                branches = {r['value']['ref'] for r in selected['rows'] if isinstance(r['value'], dict)}
                for ref in sorted(direct & branches):
                    issue('duplicate_score', owner, f'可能重复计分：“{selected["label"]}”已按条件取“{lookup(ref).get("label", ref) if lookup(ref) else ref}”的分，同一求和不能再直接加这个分支', path=owner + '.terms')
        if node.get('op') == 'ratio':
            units = []
            for name in ('numerator', 'denominator'):
                operand = node[name]
                target = lookup(operand['ref']) if 'ref' in operand else None
                kind = typ(target) if 'ref' in operand else primitive(operand['literal'])
                if kind != 'number':
                    issue('type', owner, '按比例计算的分子和分母必须都是单个数值')
                if target:
                    units.append(target.get('unit'))
            # A literal uses the other operand's unit; no automatic conversion.
            if len(units) == 2 and units[0] != units[1]:
                issue('unit', owner, '按比例计算的分子和分母单位不一致，请先统一单位')
            denominator = node['denominator']
            if 'literal' in denominator and primitive(denominator['literal']) == 'number' and denominator['literal'] == 0:
                issue('zero_denominator', owner, '分母为 0，不能按比例计算', path=owner + '.denominator')
        if node.get('op') == 'count' and node.get('refs'):
            for ref in node['refs']:
                if typ(lookup(ref)) != 'boolean':
                    issue('type', owner, '按引用计数只能数“是否”为真的项')
        if node.get('op') == 'elapsed':
            for operand in (node['from'], node['to']):
                if 'ref' in operand and typ(lookup(operand['ref'], scope)) != 'datetime':
                    issue('type', owner, '计算时间差必须引用时间资料')
                elif 'literal' in operand:
                    if parse_datetime(operand['literal']) is None:
                        issue('type', owner, '时间差常数必须是完整的日期和时间')
    try:
        dependency_order(d)
    except ValueError as exc:
        issue('cycle', str(exc), '这些规则互相依赖，形成循环；请去掉循环引用')
    options = {o['id'] for o in d['conclusion']['options']}
    if 'manual' in options:
        issue('conclusion_option', 'option.manual', '待人工判断由系统保留，可选结论不能使用 manual 这个标识')
    for row in d['conclusion']['rows']:
        if row['result'] not in options:
            issue('conclusion_option', row['id'], f'结论“{row["result"]}”不在可选结论中')

    if not errors:
        for node in d['calculations']:
            if (node['op'] == 'sum' and node['init'] == 0 and node.get('max', 0) > 0
                    and 'min' not in node and nonpositive_terms(node, nodes, lookup)):
                cap = node['max']
                issue('deduction_cap', node['id'], f'这一类扣分都是负数，“最高 {cap} 分”不会起作用；“最多扣 {cap} 分”应写成最低 -{cap} 分', path=node['id'] + '.max')
    if not errors:
        for table in [c for c in d['calculations'] if c['op'] == 'select'] + [dict(d['conclusion'], id='conclusion')]:
            _prove_table(table, lookup, nodes, issue)
    issue('author_meaning_unproved', 'decision', '请对照原文核对每条规则；平台只能检查规则本身有没有重叠或遗漏。', hint=True)
    return dict(valid=not errors, errors=errors, hints=hints)


def nonpositive_terms(node, nodes, lookup):
    """Prove each weighted term <= 0, including unbounded event counts."""
    for term in node['terms']:
        weight = Decimal(str(term['weight']))
        if weight == 0:
            continue
        if 'literal' in term:
            lo = hi = Decimal(str(term['literal']))
        else:
            target = lookup(term['ref'])
            if target is None:
                return False
            lo, hi, _ = (0, 1, True) if target.get('type') == 'boolean' else _range(target, nodes)
        bound = hi if weight > 0 else lo
        if bound is None or Decimal(str(bound)) * weight > 0:
            return False
    return True


def _prove_table(table, lookup, nodes, issue):
    """Enumerate exact axis-aligned cells, never sample a continuous interval."""
    bounds, refs, unsupported = {}, set(), False

    def walk(c):
        nonlocal unsupported
        if 'all' in c or 'any' in c:
            for child in c.get('all', c.get('any', [])):
                walk(child)
        elif 'not' in c:
            walk(c['not'])
        elif 'state_is' in c:
            unsupported = True
        else:
            left, right, op = c['left'], c['right'], c['op']
            if 'ref' in right and 'literal' in left:
                left, right = right, left
                if op == 'in':
                    unsupported = True
            if 'ref' in left and 'literal' in right:
                ref = left['ref']
                refs.add(ref)
                vals = right['literal'] if op == 'in' else [right['literal']]
                for val in vals:
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        bounds.setdefault(ref, set()).add(Decimal(str(val)))
            elif 'ref' in left or 'ref' in right:
                unsupported = True

    for row in table['rows']:
        walk(row['when'])
    axes, approximate = [], set()
    for ref in sorted(refs):
        node = lookup(ref)
        if not node:
            unsupported = True
            continue
        if node.get('type') == 'boolean' or ref.endswith('.hit'):
            axis = [(False, '否'), (True, '是')]
        elif node.get('type') == 'choice':
            axis = [(v, str(v)) for v in option_values(node)]
        elif node.get('type') == 'number' or node.get('op') or ref.endswith(('.hit_count', '.unknown_count')):
            finite = _finite_numeric(node, nodes)
            if finite is not None:
                axis = [(v, f'正好 {v}') for v in sorted(finite)]
            else:
                lo, hi, integer = _range(node, nodes)
                axis = _numeric_cells(bounds.get(ref, set()), lo, hi, integer)
                if node.get('op') or ref.endswith(('.hit_count', '.unknown_count')):
                    approximate.add(ref)
        else:
            unsupported = True
            continue
        axes.append((ref, axis))
    combinations = math.prod(len(a) for _, a in axes)
    if unsupported or combinations > MAX_COMBINATIONS:
        issue('coverage_unproved', table['id'], f'未能证明：这张表含状态、跨变量比较或超过 {MAX_COMBINATIONS} 种组合，无法穷举覆盖和遮蔽', hint=True)
        return
    # Shared ancestors make arbitrary combinations of derived values unreachable.
    roots = [_ancestors(ref, nodes) for ref, _ in axes]
    if any(roots[i] & roots[j] for i in range(len(roots)) for j in range(i)):
        issue('coverage_unproved', table['id'], '未能证明：表中变量相互依赖，不能把它们当成独立组合证明覆盖', hint=True)
        return
    reached, true_rows = set(), set()
    reported = set()
    for cells in itertools.product(*(a for _, a in axes)):
        values = {ref: cell[0] for (ref, _), cell in zip(axes, cells)}
        matches = [r for r in table['rows'] if _boolean(r['when'], values)]
        true_rows.update(r['id'] for r in matches)
        witness = {ref: cell[1] for (ref, _), cell in zip(axes, cells)}
        describe = '，'.join(f'{lookup(ref).get("label", ref)} {cell[1]}' for (ref, _), cell in zip(axes, cells)) or '所有情况'
        if not matches and 'gap' not in reported:
            issue('coverage_unproved' if approximate else 'gap', table['id'],
                  ('未能证明：推导范围中的这些值未必实际可达，' if approximate else '') + f'{describe} 时没有写怎么处理',
                  witness=witness, hint=bool(approximate))
            reported.add('gap')
        if len(matches) > 1 and table['mode'] == 'disjoint' and 'overlap' not in reported:
            names = '和'.join(f'“{r["label"]}”' for r in matches[:2])
            issue('coverage_unproved' if approximate else 'overlap', table['id'],
                  ('未能证明：推导范围中的这些值未必实际可达，' if approximate else '') + f'{describe} 同时符合{names}两种情况',
                  witness=witness, row_ids=[r['id'] for r in matches], hint=bool(approximate))
            reported.add('overlap')
        reached.update(r['id'] for r in (matches[:1] if table['mode'] == 'first_match' else matches))
    for row in table['rows']:
        if row['id'] not in reached:
            issue('shadowed' if row['id'] in true_rows else 'unreachable', row['id'],
                  f'“{row["label"]}”被前面的条件挡住，永远不会采用' if row['id'] in true_rows else f'“{row["label"]}”在声明范围内永远不会成立')



def _schema_location(decision, loc):
    raw = decision.model_dump(by_alias=True, exclude_none=True) if hasattr(decision, 'model_dump') else decision
    node_id, path = 'decision', []
    for part in loc:
        if isinstance(raw, dict) and part in raw:
            raw = raw[part]
            path.append(str(part))
        elif isinstance(raw, list) and isinstance(part, int) and part < len(raw):
            raw = raw[part]
            path.append(str(part))
        else:  # Pydantic union branch names are not author-visible paths.
            continue
        if isinstance(raw, dict) and 'id' in raw:
            node_id = raw['id']
    return node_id, '.'.join(path) or 'decision'


def _finite_numeric(node, nodes, active=None):
    """Preserve holes in finite score sets instead of inventing intermediate scores.

    For shared dependencies or an unbounded operand, use an over-approximation
    only to prove coverage; an abstract counterexample becomes an unproved hint.
    """
    active = set() if active is None else active
    if node.get('_choice_scores') is not None:
        return {Decimal(str(v)) for v in node['_choice_scores']}
    if node.get('type') == 'choice':
        scores = [o.get('value') for o in node['options']]
        return {Decimal(str(v)) for v in scores} if all(type(v) in (int, float) for v in scores) else None
    key = node.get('id')
    if key in active:
        return None
    active = active | {key}
    if node.get('op') == 'select':
        values = set()
        for row in node['rows']:
            value = row['value']
            vals = _finite_numeric(nodes.get(value['ref'].split('.')[0], {}), nodes, active) if isinstance(value, dict) else {Decimal(str(value))}
            if vals is None:
                return None
            values.update(vals)
            if len(values) > MAX_COMBINATIONS:
                return None
        return values
    if node.get('op') != 'sum':
        return None
    axes, dependencies = [], set()
    for term in node['terms']:
        if 'literal' in term:
            vals = {Decimal(str(term['literal']))}
        else:
            ref = term['ref']
            root = ref.split('.')[0]
            target = nodes.get(root, {})
            deps = _ancestors(root, nodes)
            if deps & dependencies:
                return None
            dependencies.update(deps)
            vals = _finite_numeric(target, nodes, active) if '.' not in ref or ref.endswith('.value') else None
            if vals is None:
                return None
        axes.append({v * Decimal(str(term['weight'])) for v in vals})
    if math.prod(len(a) for a in axes) > MAX_COMBINATIONS:
        return None
    values = set()
    for parts in itertools.product(*axes):
        value = Decimal(str(node['init'])) + sum(parts)
        if 'min' in node:
            value = max(value, Decimal(str(node['min'])))
        if 'max' in node:
            value = min(value, Decimal(str(node['max'])))
        values.add(value)
    return values


def _ancestors(ref, nodes, cache=None):
    cache = {} if cache is None else cache
    root = ref.split('.')[0]
    if root in cache:
        return cache[root]
    node = nodes.get(root, {})
    deps = set(references(node)) if node.get('op') or 'when' in node else set()
    cache[root] = {root} | set().union(*(_ancestors(r, nodes, cache) for r in deps))
    return cache[root]


def _range(node, nodes, active=None, cache=None):
    cache = {} if cache is None else cache
    active = set() if active is None else active
    key = node.get('id')
    if key in active:
        return None, None, False
    active = active | {key}
    if key is not None and key in cache:
        return cache[key]
    dom = node.get('domain', {})
    lo, hi, integer = dom.get('min'), dom.get('max'), dom.get('integer', False)
    if node.get('type') == 'choice':
        vals = [o['value'] for o in node['options']]
        lo, hi, integer = min(vals), max(vals), all(v % 1 == 0 for v in vals)
    elif node.get('op') == 'select':
        ranges = [_range(nodes.get(r['value']['ref'].split('.')[0], {}), nodes, active, cache)
                  if isinstance(r['value'], dict) else (r['value'], r['value'], r['value'] % 1 == 0) for r in node['rows']]
        lo = min(a for a, _, _ in ranges) if all(a is not None for a, _, _ in ranges) else None
        hi = max(b for _, b, _ in ranges) if all(b is not None for _, b, _ in ranges) else None
        integer = all(i for _, _, i in ranges)
    elif node.get('op') == 'count':
        lo, hi, integer = 0, len(node['refs']) if node.get('refs') else None, True
    elif node.get('op') == 'ratio':
        # Division may cross zero; only declared clamps provide safe bounds.
        lo, hi, integer = node.get('min'), node.get('max'), False
        # Rounding after clamping can move a bound by half a decimal place.
        if node.get('round') is not None:
            lo, hi = None, None
    elif node.get('op') == 'sum':
        lows, highs = [Decimal(str(node['init']))], [Decimal(str(node['init']))]
        integer = node['init'] % 1 == 0
        for term in node['terms']:
            if 'literal' in term:
                a = b = term['literal']
                ii = a % 1 == 0
            else:
                ref = term['ref']
                target = nodes.get(ref.split('.')[0], {})
                if ref.endswith(('.hit_count', '.unknown_count')):
                    a, b, ii = 0, 1 if not target.get('each') else None, True
                else:
                    a, b, ii = _range(target, nodes, active, cache)
            weight = Decimal(str(term['weight']))
            a = Decimal(str(a)) if a is not None else None
            b = Decimal(str(b)) if b is not None else None
            if weight < 0:
                a, b = b, a
            lows.append(None if a is None else a * weight)
            highs.append(None if b is None else b * weight)
            integer = integer and ii and weight % 1 == 0
        lo = sum(lows) if None not in lows else None
        hi = sum(highs) if None not in highs else None
        if node.get('min') is not None:
            lo = Decimal(str(node['min'])) if lo is None else max(lo, Decimal(str(node['min'])))
            hi = None if hi is None else max(hi, Decimal(str(node['min'])))
        if node.get('max') is not None:
            hi = Decimal(str(node['max'])) if hi is None else min(hi, Decimal(str(node['max'])))
            lo = None if lo is None else min(lo, Decimal(str(node['max'])))
    if key is not None:
        cache[key] = (lo, hi, integer)
    return lo, hi, integer


def _numeric_cells(points, lo, hi, integer):
    lo = Decimal(str(lo)) if lo is not None else None
    hi = Decimal(str(hi)) if hi is not None else None
    points = sorted(points | ({lo} if lo is not None else set()) | ({hi} if hi is not None else set()))
    points = [p for p in points if (lo is None or p >= lo) and (hi is None or p <= hi)]
    cuts = [None] + points + [None]
    cells = []
    for a, b in zip(cuts, cuts[1:]):
        if a is None and lo is not None or b is None and hi is not None:
            continue
        v = (a + b) / 2 if a is not None and b is not None else (b - 1 if a is None and b is not None else (a + 1 if a is not None else Decimal(0)))
        if integer:
            v = Decimal(math.floor(a) + 1) if a is not None else (Decimal(math.ceil(b) - 1) if b is not None else Decimal(0))
            if b is not None and v >= b:
                continue
        label = f'{a}～{b}之间' if a is not None and b is not None else (f'小于 {b}' if a is None and b is not None else (f'大于 {a}' if a is not None else '任意数值'))
        cells.append((v, label))
    cells.extend((p, f'正好 {p}') for p in points if not integer or p % 1 == 0)
    return cells


def _boolean(c, values):
    if 'all' in c:
        return all(_boolean(x, values) for x in c['all'])
    if 'any' in c:
        return any(_boolean(x, values) for x in c['any'])
    if 'not' in c:
        return not _boolean(c['not'], values)
    def number(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return Decimal(str(value))
        return [number(v) for v in value] if isinstance(value, list) else value
    left, right = (number(values[x['ref']] if 'ref' in x else x['literal']) for x in (c['left'], c['right']))
    if c['op'] in ('eq', 'ne', 'in'):
        eq = lambda a, b: (isinstance(a, bool) == isinstance(b, bool)) and a == b
        match = any(eq(left, v) for v in right) if c['op'] == 'in' else eq(left, right)
        return not match if c['op'] == 'ne' else match
    return {'lt': lambda: left < right, 'lte': lambda: left <= right,
            'gt': lambda: left > right, 'gte': lambda: left >= right}[c['op']]()
