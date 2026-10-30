"""Project rule-owned user inputs into the existing general-input form."""
from copy import deepcopy
import math


def user_fields(rules):
    fields = []
    for node in rules['inputs']:
        if node['source'] != 'user_field':
            continue
        kind = node['type']
        field = dict(key=node.get('binding') or node['id'], label=node['label'],
                     description=node.get('help') or '', required=False, decision_input=node['id'])
        for key in ('group', 'ui_section'):
            if node.get(key) is not None:
                field[key] = node[key]
        if kind == 'choice':
            field.update(type='select', options=[dict(value=o['id'], label=o['label']) for o in node['options']])
        elif kind == 'boolean':
            # A switch defaults to false; an unanswered yes/no must stay missing.
            field.update(type='select', options=[dict(value='true', label='是'), dict(value='false', label='否')])
        elif kind == 'datetime':
            field.update(type='date', format='datetime-local', step={'second': 1, 'minute': 60, 'hour': 3600, 'day': 86400}[node['precision']])
        elif kind == 'number':
            field.update(type='number', step=1 if (node.get('domain') or {}).get('integer') else 'any')
        elif kind == 'text':
            field.update(type='text', maxLength=node['max_length'])
        else:
            # Event lists already have a host binding; retain the same JSON value shape.
            field.update(type='textarea')
        fields.append(field)
    return fields


def merge_schema(schema, rules):
    result = deepcopy(schema or {})
    generated = user_fields(rules) if rules else []
    keys = {f['key'] for f in generated}
    result['fields'] = [f for f in result.get('fields', [])
                        if not f.get('decision_input') and f.get('key') not in keys] + generated
    return result


def bound_value(inputs, key):
    # Form keys are literal binding strings; API callers may also send nested objects.
    if not isinstance(inputs, dict):
        return None
    if key in inputs:
        return inputs[key]
    value = inputs
    for part in key.split('.'):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def scalar_value(node, value):
    """Forms submit strings; preserve false/zero and leave bad values for validation."""
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if not isinstance(value, str):
        return value
    if node['type'] == 'boolean' and value in ('true', 'false'):
        return value == 'true'
    if node['type'] == 'number':
        try:
            return int(value)
        except ValueError:
            pass
        try:
            number = float(value)
            if math.isfinite(number):
                return int(number) if number.is_integer() else number
        except ValueError:
            pass
    if node['type'] == 'events':
        import json
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value
