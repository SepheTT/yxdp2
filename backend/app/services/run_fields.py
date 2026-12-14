"""Questions an author asks the user before every run, independent of task type.

The author declares the questions; the host compiles them into the version's
``input_schema`` with the ``asked_at_run`` marker, binds the user's answers
verbatim into the run record, and gives the model only one fixed text block.
A version without marked fields behaves exactly as before: every helper here
returns its input unchanged or an empty result.
"""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from app.core.database import loads_json

MARKER = 'asked_at_run'
KEY_PREFIX = 'ask_'
VALUE_MAX = 200
# A pasted name list (one item per line); same value as schemas.general_authoring.NAME_LIST_MAX.
LIST_MAX = 5000
HEADING = '【使用者本次填写】'
MISSING = '使用者未填写'
YES_NO = ('是', '否')
# Keys the platform already gives meaning to; a generated key never takes one.
RESERVED_KEYS = frozenset({'encounter', 'encounters', 'focus', 'focus_scope', 'input', 'notes',
                           'file', 'mapping', 'material', 'material_file'})


def new_key(taken=()) -> str:
    while True:
        key = KEY_PREFIX + uuid4().hex[:8]
        if key not in taken and key not in RESERVED_KEYS:
            return key


def assign_keys(fields: list[dict], existing: list[dict]) -> list[dict]:
    """Keep the keys the host issued earlier; issue a new one for each new row."""
    issued = {field['key'] for field in existing}
    if any(field.get('key') and field['key'] not in issued for field in fields):
        raise ValueError('run_field_key_unknown')
    taken = set(issued)
    result = []
    for field in fields:
        key = field.get('key') or new_key(taken)
        taken.add(key)
        result.append(dict(field, key=key))
    return result


def schema_field(field: dict) -> dict:
    """The input_schema field for one declared question (the run page renders it as-is)."""
    result = dict(key=field['key'], label=field['label'], required=bool(field.get('required', True)),
                  asked_at_run=True)
    if field.get('yes_no'):
        result.update(type='select', options=[dict(value=value, label=value) for value in YES_NO])
    elif field.get('name_list'):
        result.update(type='textarea', maxLength=LIST_MAX, name_list=True, list_section=field['list_section'])
        if field.get('example'):
            result['example'] = field['example']
    else:
        result.update(type='text', maxLength=VALUE_MAX)
        if field.get('example'):
            result['example'] = field['example']
    return result


def merge_into_schema(schema: dict | None, fields: list[dict]) -> dict:
    """Append the declared questions after every existing field; refuse a key collision."""
    result = deepcopy(schema or {})
    existing = [item for item in result.get('fields') or [] if not is_asked_field(item)]
    keys = {item.get('key') for item in existing if isinstance(item, dict)}
    generated = [schema_field(field) for field in fields]
    if any(item['key'] in keys or item['key'] in RESERVED_KEYS for item in generated):
        raise ValueError('run_field_key_conflict')
    result['fields'] = existing + generated
    return result


def compile_form(form, spec: dict) -> None:
    """Merge a form's declared questions into a candidate spec (after rule compilation)."""
    fields = [field.model_dump() for field in getattr(form, 'run_fields', None) or []]
    shape = getattr(form, 'author_shape', None)
    titles = {section.title for section in getattr(shape, 'sections', None) or []}
    if any(field.get('name_list') and field['list_section'] not in titles for field in fields):
        # The evaluated section must be one of the report's own sections.
        raise ValueError('run_field_list_section_unknown')
    if fields:
        spec['input_schema'] = merge_into_schema(spec.get('input_schema'), fields)


def is_asked_field(field) -> bool:
    """A well-formed declared question: host key, marker, and only the two shapes the host compiles."""
    if not isinstance(field, dict) or field.get(MARKER) is not True:
        return False
    key = field.get('key')
    return (isinstance(key, str) and len(key) == len(KEY_PREFIX) + 8 and key.startswith(KEY_PREFIX)
            and all(c in '0123456789abcdef' for c in key[len(KEY_PREFIX):])
            and (field.get('type') == 'text' and not field.get('name_list') or field.get('type') == 'select'
                 and [o.get('value') if isinstance(o, dict) else o for o in field.get('options') or []] == list(YES_NO)
                 or field.get('type') == 'textarea' and field.get('name_list') is True
                 and isinstance(field.get('list_section'), str) and bool(field['list_section'])))


def value_max(field: dict) -> int:
    return LIST_MAX if field.get('name_list') else VALUE_MAX


def name_list_field(version: dict) -> dict | None:
    """The version's single declared name list, or None."""
    return next((field for field in asked_fields(version) if field.get('name_list')), None)


def _schema(version: dict) -> dict:
    schema = version.get('input_schema')
    if schema is None:
        schema = loads_json(version.get('input_schema_json'), {})
    return schema if isinstance(schema, dict) else {}


def asked_fields(version: dict) -> list[dict]:
    return [field for field in _schema(version).get('fields') or [] if is_asked_field(field)]


def answer(value) -> str | None:
    text = '' if value is None else str(value).strip()
    return text or None


def answers(fields: list[dict], inputs: dict | None) -> list[dict]:
    """The user's answers in declared order; ``value`` is None when not filled in."""
    inputs = inputs if isinstance(inputs, dict) else {}
    return [dict(key=field['key'], label=field['label'], value=answer(inputs.get(field['key'])))
            for field in fields]


def block_text(items: list[dict]) -> str:
    if not items:
        return ''
    return '\n'.join([HEADING, *(f"{item['label']}：{item['value'] if item['value'] is not None else MISSING}"
                                 for item in items)])


def split_inputs(version: dict, inputs: dict) -> tuple[dict, str, list[dict]]:
    """(other inputs, the model's text block, structured answers).

    Both run entries (studio trial and formal run) call this one function; the
    other inputs go through the unchanged legacy text builder. Without marked
    fields the inputs come back as the same object with an empty block.
    """
    fields = asked_fields(version)
    if not fields:
        return inputs, '', []
    keys = {field['key'] for field in fields}
    items = answers(fields, inputs)
    shown = items
    if any(field.get('name_list') for field in fields):
        from app.services.material_blocks.record_writing import enabled as writing_enabled
        if writing_enabled(version):
            # Record writing looks the list up itself and sends only the hits.
            lists = {field['key'] for field in fields if field.get('name_list')}
            shown = [item for item in items if item['key'] not in lists]
    return {key: value for key, value in inputs.items() if key not in keys}, block_text(shown), items


def with_block(text: str, block: str) -> str:
    return text + '\n\n' + block if block else text


def missing_labels(version: dict, missing: list[str]) -> list[str]:
    """Readable names for missing required keys that are declared questions; other keys unchanged."""
    labels = {field['key']: field['label'] for field in asked_fields(version)}
    return [labels.get(key, key) for key in missing]


def snapshot_fields(version: dict) -> list[dict]:
    """What the run record freezes so a later readback shows the questions of that version."""
    return [dict(key=field['key'], label=field['label']) for field in asked_fields(version)]


def run_answers(snapshot: dict | None, inputs: dict | None) -> list[dict] | None:
    """The readback list "问题／回答" of one saved run, or None when its version asked nothing."""
    fields = (snapshot or {}).get(MARKER) if isinstance(snapshot, dict) else None
    if not isinstance(fields, list) or not fields:
        return None
    general = (inputs or {}).get('general_input') if isinstance(inputs, dict) else None
    # ``key`` lets 「用这份材料再跑一次」 fill the same questions again; pages show label and value.
    return [dict(key=item['key'], label=item['label'], value=item['value'])
            for item in answers([f for f in fields if isinstance(f, dict) and f.get('key')], general)]


def missing_required(fields: list[dict], values: dict) -> list[str]:
    return [field['label'] for field in fields if field.get('required', True) and answer(values.get(field['key'])) is None]


def clean_values(fields: list[dict], values: dict | None) -> dict:
    """Saved trial answers restricted to the declared keys; yes/no answers must be one of the options."""
    values = values if isinstance(values, dict) else {}
    result = {}
    for field in fields:
        value = values.get(field['key'])
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > value_max(field) or '\x00' in value:
            raise ValueError('run_field_value_invalid')
        if field.get('yes_no') and value.strip() and value not in YES_NO:
            raise ValueError('run_field_value_invalid')
        result[field['key']] = value
    return result


def oversized(version: dict, inputs: dict | None) -> list[dict]:
    """Declared questions whose answer is not text or is over its cap; never truncated."""
    inputs = inputs if isinstance(inputs, dict) else {}
    result = []
    for field in asked_fields(version):
        value = inputs.get(field['key'])
        if value is None:
            continue
        limit = value_max(field)
        if not isinstance(value, str) or len(value) > limit:
            result.append(dict(key=field['key'], label=field['label'], max=limit,
                               length=len(value) if isinstance(value, str) else None))
    return result


def oversized_message(items: list[dict]) -> str:
    return '；'.join(f"{item['label']}超过 {item['max']} 字（现在 {item['length']} 字），请删减后再开始"
                    if item['length'] is not None else f"{item['label']}只能填文字" for item in items)


def require_fitting(version: dict, inputs: dict | None) -> None:
    """Both run entries refuse an over-long or non-text answer before it is stringified."""
    if items := oversized(version, inputs):
        raise RunFieldTooLong(items)


class RunFieldTooLong(ValueError):
    def __init__(self, items):
        super().__init__('run_field_too_long')
        self.items = items
        self.detail = dict(error='run_field_too_long', code='run_field_too_long',
                           fields=[item['label'] for item in items], message=oversized_message(items))
