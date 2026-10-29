"""Shape tolerance for model proposals only; saved decision/v1 stays strict."""
from copy import deepcopy
import hashlib

from pydantic import ValidationError


SCORE_UNITS = {'分', '分值', '得分'}
COMPARE_OPS = {'eq', 'ne', 'lt', 'lte', 'gt', 'gte', 'in'}


def option_id(parent, index):
    """Stable ordinal ids, bounded by decision/v1's 64-character Key."""
    suffix = f'_option_{index}'
    if len(parent) + len(suffix) > 64:
        parent = parent[:64 - len(suffix) - 9] + '_' + hashlib.sha256(parent.encode()).hexdigest()[:8]
    return parent + suffix


def drafting_json_schema(schema):
    """Advertise the compact input accepted before strict Pydantic validation.

    Only authoring envelopes call this; persisted/API decision/v1 is unchanged.
    Keep the full form accepted for existing drafts and scoped modifications.
    """
    schema = deepcopy(schema)
    definitions = schema.get('$defs', {})
    if 'Option' in definitions:
        option = definitions['Option']
        option['required'] = ['label', 'value']
        option['properties']['id']['description'] = '省略，由平台按所属节点 id + 序号生成；修改旧节点时可保留原 id'
    if 'Basis' in definitions:
        definitions['Basis'] = {'anyOf': [definitions['Basis'], {'type': 'string', 'minLength': 1}],
                                'description': '短字符串是逐字引文，展开为 basis.quote；作者口径也可用 author_text 对象'}
    if 'Sum' in definitions:
        term = definitions['Sum']['properties']['terms']['items']
        definitions['Sum']['properties']['terms']['items'] = {'anyOf': [term, {'type': 'string', 'minLength': 1}, {'type': 'number'}]}
    if 'Ratio' in definitions:
        for name in ('numerator', 'denominator'):
            operand = definitions['Ratio']['properties'][name]
            operand['anyOf'].extend([{'type': 'string', 'minLength': 1}, {'type': 'number'}])
    if 'SelectRow' in definitions:
        definitions['SelectRow']['properties']['value']['anyOf'].append({'type': 'string', 'minLength': 1, 'description': '已声明的数值节点 id 或选择题 id.value'})
    # Conditions occur in rows, checks, event filters and recursively in all/any/not.
    compact_compare = {'type': 'array', 'minItems': 3, 'maxItems': 3,
                       'prefixItems': [{'type': 'string', 'minLength': 1},
                                       {'enum': sorted(COMPARE_OPS)}, {}], 'items': False,
                       'description': '[引用id, 比较运算, 常数]，第三项始终是 literal'}
    for name in ('All', 'AnyOf', 'Not', 'SelectRow', 'ConclusionRow', 'Check', 'Manual', 'Count'):
        properties = definitions.get(name, {}).get('properties', {})
        for key in ('all', 'any', 'not', 'when', 'where'):
            if key not in properties:
                continue
            target = properties[key]['items'] if key in ('all', 'any') else properties[key]
            if 'anyOf' in target:
                target['anyOf'].append(deepcopy(compact_compare))
    return schema


def normalize_output(value, known_nodes=()):
    """Expand compact proposals and unambiguous aliases in rule-bearing positions.

    Never recurse into JSON literals, option values, quotes or question text.
    Conflicting left/ref, unknown keys and missing business rules stay invalid.
    """
    value = deepcopy(value)
    declared = set()
    def declarations(node):
        if isinstance(node, dict):
            if isinstance(node.get('id'), str) and ('op' in node or 'type' in node):
                declared.add(node['id'])
                if node.get('type') == 'choice':
                    declared.add(node['id'] + '.value')
            for key in ('inputs', 'calculations', 'node', 'decision', 'subtotal', 'total'):
                child = node.get(key)
                for item in child if isinstance(child, list) else [child]:
                    declarations(item)
    declarations(value)
    for node in known_nodes:
        declarations(node)

    def condition(node):
        if (isinstance(node, list) and len(node) == 3 and isinstance(node[0], str)
                and isinstance(node[1], str) and node[1] in COMPARE_OPS):
            return dict(op=node[1], left=dict(ref=node[0]), right=dict(literal=node[2]))
        if isinstance(node, list) and node and all(isinstance(child, (list, dict)) for child in node):
            # A bare list of conditions (e.g. inside "any") means all of them hold together.
            return dict(all=[condition(child) for child in node])
        if not isinstance(node, dict):
            return node
        if (set(node) == {'ref', 'op', 'right'} and isinstance(node['op'], str) and node['op'] in COMPARE_OPS
                and isinstance(node['ref'], dict) and set(node['ref']) == {'ref'}
                and isinstance(node['ref']['ref'], str)):
            node['left'] = node.pop('ref')
        for key in ('all', 'any'):
            if isinstance(node.get(key), list):
                node[key] = [condition(child) for child in node[key]]
        if 'not' in node:
            node['not'] = condition(node['not'])
        return node

    def rules(node, *, conclusion=False):
        if not isinstance(node, dict):
            return
        if isinstance(node.get('basis'), str):
            node['basis'] = dict(quote=node['basis'])
        # A score is a plain number: "分" is a label, not a measuring unit; mixed use broke sum unit checks.
        if node.get('op') in ('sum', 'select', 'ratio') and node.get('unit') in SCORE_UNITS:
            del node['unit']
        # A time input's label already says which moment it is ("首次病程记录完成时间"); the record
        # standards here use hour limits, so minute precision is the comparable default. A record
        # that only has a date still fails that precision and goes to manual review.
        if node.get('type') == 'datetime':
            if not node.get('meaning') and isinstance(node.get('label'), str):
                node['meaning'] = node['label']
            node.setdefault('precision', 'minute')
        missing = node.get('missing')
        if isinstance(missing, dict) and isinstance(missing.get('basis'), str):
            missing['basis'] = dict(quote=missing['basis'])
        if isinstance(missing, dict) and missing.get('action') == 'unknown':
            # action=unknown cannot consume defaults; keep basis/other keys so
            # contradictory or unrecognised declarations still fail validation.
            missing.pop('statuses', None)
            missing.pop('value', None)
        for key in ('when', 'where'):
            if key in node:
                node[key] = condition(node[key])
        if node.get('op') == 'sum' and isinstance(node.get('terms'), list):
            node['terms'] = [dict(ref=t) if isinstance(t, str) else dict(literal=t)
                             if type(t) in (int, float) else t for t in node['terms']]
        if node.get('op') == 'ratio':
            for key in ('numerator', 'denominator'):
                operand = node.get(key)
                if isinstance(operand, str):
                    node[key] = dict(ref=operand)
                elif type(operand) in (int, float):
                    node[key] = dict(literal=operand)
        if 'when' in node and isinstance(node.get('value'), str) and node['value'] in declared:
            node['value'] = dict(ref=node['value'])
        # A conclusion has no id in decision/v1. Its reserved owning id is global_conclusion.
        conclusion = conclusion or ('options' in node and 'rows' in node and 'type' not in node and 'op' not in node)
        owner = 'global_conclusion' if conclusion else node.get('id')
        aliases = {}
        options = node.get('options')
        if isinstance(owner, str) and isinstance(options, list):
            for index, option in enumerate(options, 1):
                if not isinstance(option, dict):
                    continue
                if 'id' not in option:
                    if 'value' not in option:
                        raise ValueError('紧凑选项必须写明 label 和 value')
                    option['id'] = option_id(owner, index)
                    if conclusion:
                        alias = option['value']
                        if not isinstance(alias, str) or not alias or alias in aliases:
                            raise ValueError('结论选项 value 必须是唯一的非空字符串')
                        aliases[alias] = option['id']
                # Do not create option.basis. Old explicit metadata remains readable.
                if isinstance(option.get('basis'), str):
                    option['basis'] = dict(quote=option['basis'])
        if aliases:
            values = [o['value'] for o in options if isinstance(o, dict) and isinstance(o.get('value'), str)]
            if len(values) != len(set(values)):
                raise ValueError('结论选项 value 必须是唯一的非空字符串')
            ids = {o.get('id') for o in options if isinstance(o, dict)}
            if any(alias in ids and alias != key for alias, key in aliases.items()):
                raise ValueError('结论选项 value 与选项 id 冲突')
            for row in node.get('rows', []):
                if isinstance(row, dict) and isinstance(row.get('result'), str):
                    row['result'] = aliases.get(row['result'], row['result'])
        for key in ('inputs', 'calculations', 'checks', 'manual', 'rows', 'items', 'sections'):
            if isinstance(node.get(key), list):
                for child in node[key]:
                    rules(child)
        # subtotal/total must use the same expansion as ordinary calculations.
        for key in ('node', 'conclusion', 'subtotal', 'total', 'decision'):
            rules(node.get(key), conclusion=key == 'conclusion')

    rules(value)
    # An outline question that names no rule belongs to the overall conclusion (still shown to the author).
    if isinstance(value, dict) and 'sections' in value and isinstance(value.get('questions'), list):
        for question in value['questions']:
            if isinstance(question, dict) and not question.get('rule_id') and not question.get('path'):
                question['rule_id'] = 'conclusion'
    from app.schemas.decision_choice import canonical_choices
    return canonical_choices(value) if isinstance(value, dict) else value


def format_error(exc, limit=6):
    """Bound retry feedback, including validation errors wrapped by the client."""
    cause = exc
    while not isinstance(cause, ValidationError) and cause.__cause__ is not None:
        cause = cause.__cause__
    if not isinstance(cause, ValidationError):
        return '\n'.join(str(exc).splitlines()[:limit])[:1400]
    branches = {'All', 'AnyOf', 'Not', 'Compare', 'StateIs', 'Ref', 'Value',
                'ScalarInput', 'EventsInput', 'Check', 'Manual', 'Conclusion',
                'SelectRow', 'ConclusionRow'}
    reasons = {'missing': '缺少必填字段', 'extra_forbidden': '字段不允许',
               'literal_error': '取值不在允许范围', 'union_tag_invalid': '节点类型不支持',
               'union_tag_not_found': '缺少节点类型', 'string_type': '应为字符串',
               'list_type': '应为数组', 'dict_type': '应为对象',
               'model_type': '应为对象', 'int_type': '应为整数'}
    errors = cause.errors(include_url=False)
    # Missing-field errors carry the whole offending object. Use its explicit
    # shape to hide rejected union alternatives (never infer business content).
    selected = {}
    for error in errors:
        node = error.get('input')
        loc = error['loc']
        if error['type'] != 'missing' or not isinstance(node, dict) or len(loc) < 2:
            continue
        shapes = [branch for key, branch in [('all', 'All'), ('any', 'AnyOf'), ('not', 'Not'),
                  ('op', 'Compare'), ('state_is', 'StateIs'), ('ref', 'Ref'), ('literal', 'Value')]
                  if key in node and not (key == 'ref' and 'op' in node)]
        if loc[-2] in branches and len(shapes) == 1:
            selected[loc[:-2]] = shapes[0]
    lines, seen = [], set()
    for error in errors:
        if any(part in branches and error['loc'][:index] in selected and selected[error['loc'][:index]] != part
               for index, part in enumerate(error['loc'])):
            continue
        path = '.'.join('*' if isinstance(p, int) else str(p) for p in error['loc'] if p not in branches) or '$'
        reason = reasons.get(error['type'], '值不符合字段约束')
        if error['type'] == 'value_error':
            reason = error['msg'].removeprefix('Value error, ')[:100]
        key = (path, reason)
        if key in seen:
            continue
        seen.add(key)
        lines.append(f'{path[:100]}: {reason}')
        if len(lines) == limit:
            break
    return '\n'.join(lines)
