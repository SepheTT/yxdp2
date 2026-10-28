"""Choice identity is an option id. Scores are metadata, never fact identity."""
from copy import deepcopy


def choice_id(node, value):
    options = node.get('options', [])
    if isinstance(value, str) and any(o['id'] == value for o in options):
        return value
    if type(value) not in (str, int, float, bool):
        raise ValueError('不支持的选项，请使用选项编号')
    matches = [o['id'] for o in options if o.get('value') is not None
               and isinstance(value, bool) == isinstance(o['value'], bool) and value == o['value']]
    if len(matches) == 1:
        return matches[0]
    raise ValueError('旧选项值不能唯一对应具体条件，请重新选择选项' if matches else '不支持的选项，请使用选项编号')


def canonical_choices(value, extra_inputs=()):
    """Read old unique value references; ambiguous references remain invalid.

    Does not guess which of two equal-scoring conditions was meant. Never walk
    arbitrary literal JSON, option metadata, source quotes or question text.
    """
    value = deepcopy(value)
    inputs = {}
    root = value.get('decision', value)
    for node in list(extra_inputs) + root.get('inputs', []):
        inputs[node['id']] = node
        for child in node.get('items', []):
            inputs[node['id'] + '.' + child['id']] = child
    def mapped(node, raw):
        try:
            return choice_id(node, raw)
        except ValueError:
            return raw
    def walk(node):
        if not isinstance(node, dict):
            return
        if node.get('type') == 'choice' and node.get('missing', {}).get('action') == 'use_value':
            node['missing']['value'] = mapped(node, node['missing']['value'])
        if 'left' in node and 'right' in node:
            for side, other in [('left', 'right'), ('right', 'left')]:
                ref = node[side].get('ref')
                definition = inputs.get(ref, {})
                if definition.get('type') == 'choice' and 'literal' in node[other]:
                    raw = node[other]['literal']
                    node[other]['literal'] = ([mapped(definition, v) for v in raw]
                        if node.get('op') == 'in' and isinstance(raw, list) else mapped(definition, raw))
        for key in ('inputs', 'items', 'calculations', 'checks', 'manual', 'rows', 'all', 'any'):
            for child in node.get(key, []):
                walk(child)
        for key in ('when', 'where', 'not', 'subtotal', 'total', 'conclusion', 'decision', 'node'):
            walk(node.get(key))
    walk(value)
    return value
