"""Expand compact table submissions before the existing evidence validators."""
from copy import deepcopy
import hashlib
import json


# Table-original metadata repeats source_ref as unit_id. Read-tool chunk IDs
# are independent locators and must remain usable by read_skill_kb_section.
_REF_FIELDS = frozenset({'source_ref', 'unit_id'})


def _aliases(registry):
    state = getattr(registry, '_table_source_aliases', None)
    if state is None:
        state = dict(forward={}, reverse={})
        registry._table_source_aliases = state
    return state


def _alias_for(ref, reverse):
    # Derived from the original ref (already registry-token scoped), so every
    # packet of one object sees identical originals; resolution still needs this
    # registry to have projected it.
    digest = hashlib.sha256(ref.encode('utf-8')).hexdigest()
    for size in range(10, len(digest) + 1, 2):
        alias = f'r_{digest[:size]}'
        if reverse.get(alias, ref) == ref:
            return alias
    raise ValueError('table_source_alias_collision')


def original_ref(registry, ref):
    state = getattr(registry, '_table_source_aliases', None)
    if not isinstance(ref, str):
        return ref
    if state and ref in state['reverse']:
        return state['reverse'][ref]
    # Membership in the sent registry is the authority, not the ID's spelling.
    if ref.startswith('r_'):
        window = registry.delivery_windows.get(ref[2:])
        if window and window.get('actually_sent') and window.get('sent_ranges'):
            return ref[2:]
    return ref


def source_refs(payload, registry, *, compact=False):
    """Transport projection only; receipts/windows and persisted IDs stay original."""
    if registry is None:
        return deepcopy(payload)
    state = _aliases(registry) if compact else None

    def visit(value):
        if isinstance(value, list):
            return [visit(v) for v in value]
        if not isinstance(value, dict):
            return value
        result = {k: visit(v) for k, v in value.items()}
        for key in _REF_FIELDS & value.keys():
            ref = value[key]
            if not isinstance(ref, str):
                continue
            if compact:
                known = ref in registry.delivery_windows or registry.get(ref) is not None
                if known:
                    if ref not in state['forward']:
                        alias = _alias_for(ref, state['reverse'])
                        state['forward'][ref] = alias
                        state['reverse'][alias] = ref
                    result[key] = state['forward'][ref]
            else:
                result[key] = original_ref(registry, ref)
        return result
    return visit(payload)


def table_row_original(row):
    return row.get('original_text') or '；'.join(f'{key}：{value}' for key, value in row.get('fields', {}).items())


def table_cells(obj):
    """Stable cell numbers within the frozen object; columns alone must be unique."""
    cells = []
    stable = 'unreadable_cells' in (obj or {})
    for row in (obj or {}).get('rows', []):
        fields = row.get('fields', {}).items()
        for column, value in sorted(fields) if stable else fields:
            cells.append(dict(cell_ref=f'c{len(cells) + 1}', row=row['row'], column=column,
                              quote=str(value) if value is not None else ''))
    return cells


def cell_locators(obj):
    return [dict(cell_ref=cell['cell_ref'], row=cell['row'], column=cell['column'],
                 value=cell['quote']) for cell in table_cells(obj)]


def expand_submission(args, *, registry, object_ids=(), frozen_object=None, columns=None, cell_locations=None):
    if isinstance(args, dict):
        args = dict(args)
        for field in ('rows', 'columns'):
            if isinstance(args.get(field), str):
                try:
                    decoded = json.loads(args[field])
                except (ValueError, TypeError):
                    continue
                if isinstance(decoded, list):
                    args[field] = decoded
    value = source_refs(args, registry)
    if not isinstance(value, dict):
        return value
    if columns is not None and 'columns' not in value:
        value['columns'] = list(columns)
    for row_index, row in enumerate(value.get('rows', []) if isinstance(value.get('rows'), list) else []):
        if not isinstance(row, dict) or not isinstance(row.get('cells'), dict):
            continue
        cells = row['cells']
        if 'object_id' not in cells and len(object_ids) == 1:
            cells['object_id'] = object_ids[0]
        for basis_index, claim in enumerate(row.get('basis', []) if isinstance(row.get('basis'), list) else []):
            if not isinstance(claim, dict) or 'cell_ref' not in claim:
                continue
            if not frozen_object:
                raise ValueError('table_cell_ref_invalid')
            # Leave invalid table claims intact for resolve_item_basis to reject
            # individually; never discard conflicting fields or the whole batch.
            if set(claim) - {'cell_ref', 'source_ref'} or cells.get('object_id') != frozen_object.get('item_key'):
                continue
            locator = claim['cell_ref']
            coordinate = locator
            if isinstance(locator, dict) and not set(locator) - {'row', 'column', '行', '列'}:
                # Aliases may name a coordinate, never choose among conflicting
                # values or infer a row/column the frozen object does not contain.
                rows = [locator[k] for k in ('row', '行') if k in locator]
                cols = [locator[k] for k in ('column', '列') if k in locator]
                if (rows and cols and all(type(r) is int and r == rows[0] for r in rows)
                        and all(isinstance(c, str) and c == cols[0] for c in cols)):
                    coordinate = dict(row=rows[0], column=cols[0])
            candidates = []
            for cell in table_cells(frozen_object):
                if ((isinstance(locator, str) and locator in (cell['cell_ref'], cell['column']))
                        or (isinstance(coordinate, dict) and coordinate == dict(row=cell['row'], column=cell['column']))):
                    candidates.append(cell)
            if len(candidates) != 1 or not candidates[0]['quote']:
                continue
            cell = candidates[0]
            windows = [w for w in registry.delivery_windows.values()
                       if w['source'].get('source_kind') == 'table_object'
                       and w['source'].get('object_id') == cells['object_id']
                       and w['source'].get('row') == cell['row']
                       and w['source'].get('table_ref') == {k: frozen_object[k] for k in
                           ('file_id', 'file_hash', 'sheet', 'item_key', 'row_indices', 'source_type')}
                       and cell['quote'] in w['text']
                       and ('source_ref' not in claim or claim['source_ref'] == w['source_ref'])]
            if len(windows) != 1:
                continue
            if cell_locations is not None:
                # Display-only; a row the frozen object lacks just loses the row view, never the claim.
                fields = next((r.get('fields') for r in frozen_object.get('rows') or [] if r.get('row') == cell['row']), None)
                cell_locations.setdefault(row_index, {})[basis_index] = dict(
                    cell_ref=deepcopy(locator), row=cell['row'], column_name=cell['column'],
                    **({'fields': deepcopy(fields)} if fields else {}))
            claim.clear()
            claim.update(source_ref=windows[0]['source_ref'], quote=cell['quote'])
    return value


def compact_basis_schema(*, page_no=False, allow_cell_refs=True):
    schema = dict(type='object', additionalProperties=False,
        properties=dict(source_ref=dict(type='string', description='本次返回的短编号'),
                        quote=dict(type='string', description='逐字原文')))
    if allow_cell_refs:
        schema['properties']['cell_ref'] = dict(description='对象单元格：列名、c编号或{row,column}', anyOf=[
            dict(type='string'), dict(type='object', additionalProperties=False,
                required=['row', 'column'], properties=dict(row=dict(type='integer'), column=dict(type='string')))])
        schema['anyOf'] = [dict(required=['source_ref', 'quote']), dict(required=['cell_ref'])]
    else:
        schema['required'] = ['source_ref', 'quote']
    if page_no:
        schema['properties']['page_no'] = dict(type='integer')
    return schema
