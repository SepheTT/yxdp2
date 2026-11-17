"""One frozen membership result for reads, page unions and missing-input owners."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError

VERSION = 'required-source-rows/v1'


def row_locations(row):
    """Original row plus explicit shared cells/header anchors, never fill-down."""
    sources = deepcopy(row['sources'])
    if row.get('data_type') == 'PDF_TABLE_ROW':
        sources.extend(deepcopy(s) for values in row.get('field_sources', {}).values() for s in values)
        if row['sources']:
            base = row['sources'][0]
            for binding in row.get('verification', {}).get('header_bindings', {}).values():
                for cell in binding['header_cells']:
                    if cell['char_start'] < cell['char_end']:
                        sources.append(dict(base, row_no=cell['row_no'],
                            char_start=cell['char_start'], char_end=cell['char_end']))
    from app.services.check_items_contract import digest
    return list({digest(s):s for s in sources}.values())


def select(snapshot, sets, *, selection=None, parent_rows=None):
    # Source sets declare confirmed existing material, not optional candidates.
    # Association fields are for computations/shape proofs, never a substitute
    # for a whole-category background declaration. Their operands/witnesses are
    # members of these same sets, so this union retains all dependencies too.
    background = {}
    rows = {}
    parent_rows = parent_rows or {}
    selected = None
    if selection is not None:
        from app.services.packet_material_selection import validate_result
        validate_result(selection)
        selected = set(selection['kept_row_ids'])
        candidates = set(selected) | set(selection['excluded_row_ids'])
        if not candidates <= {m['row_id'] for prepared in sets.values() for m in prepared['members']}:
            raise ItemIdentityError('background_result_membership_invalid')
    for key, prepared in sets.items():
        for member in prepared['members']:
            rid = member['row_id']
            rows[rid] = row_locations(member)
            if selected is None or rid not in candidates or rid in selected:
                background.setdefault(rid, []).append('source_set:'+key)
    by_object = {}
    for obj in snapshot['objects']:
        reasons = deepcopy(background)
        for member in obj['members']:
            rid = member['row_id']
            rows[rid] = row_locations(member)
            reasons.setdefault(rid, []).append('object_original')
            parent_id = member.get('parent_row_id')
            if parent_id:
                parent = parent_rows.get(parent_id)
                if parent is None or parent['detail_id'] != member['detail_id']:
                    raise ItemIdentityError('raw_parent_context_missing')
                rows[parent_id] = deepcopy(parent['sources'])
                reasons.setdefault(parent_id, []).append('raw_parent_context')
        if selection is not None:
            for rid, bindings in selection['protected_by_object'][obj['object_id']].items():
                if rid not in rows:
                    raise ItemIdentityError('background_dependency_missing')
                reasons.setdefault(rid, []).extend(b for b in bindings if b not in reasons.get(rid, []))
        by_object[obj['object_id']] = dict(row_ids=sorted(reasons), reasons=reasons)
    if selection is not None:
        wanted = {rid for binding in by_object.values() for rid in binding['row_ids']}
        rows = {rid:locations for rid, locations in rows.items() if rid in wanted}
    return dict(schema_version=VERSION, by_object=by_object, rows=rows)


def page_scope(required, object_ids):
    if required.get('schema_version') != VERSION or not set(object_ids) <= set(required['by_object']):
        raise ItemIdentityError('packet_required_sources_invalid')
    bindings = {oid:deepcopy(required['by_object'][oid]) for oid in object_ids}
    wanted = {rid for binding in bindings.values() for rid in binding['row_ids']}
    return dict(schema_version=VERSION, by_object=bindings,
        rows={rid:deepcopy(required['rows'][rid]) for rid in sorted(wanted)})


def validate_delivery(required, mapping):
    """Prove every required source interval, rather than only a row's presence."""
    if required.get('schema_version') != VERSION:
        raise ItemIdentityError('packet_required_sources_invalid')
    if any(b.get('complete') is False for b in required['by_object'].values()):
        raise ItemIdentityError('packet_required_source_not_delivered')
    wanted = {rid for b in required['by_object'].values() for rid in b['row_ids']}
    if wanted != set(required['rows']):
        raise ItemIdentityError('packet_required_sources_invalid')
    delivered = {}
    for material in mapping.values():
        if material['kind'] == 'source_row':
            for rid in material['object_ids']:
                delivered.setdefault(rid, []).append(material)
    for rid, locations in required['rows'].items():
        if not locations:
            raise ItemIdentityError('packet_required_source_not_delivered')
        for loc in locations:
            intervals = []
            for material in delivered.get(rid, []):
                source = material.get('source') or {}
                if (source.get('unit_id') == loc['unit_id'] and source.get('citation_eligible') is not False
                        and (not loc.get('representation') or source.get('representation') == loc['representation'])
                        and (loc.get('page_no') is None or source.get('page_no') == loc['page_no'])
                        and source['end']-source['start'] == len(material['text'])):
                    intervals.append((source['start'],source['end']))
            end = loc['char_start']
            for lo,hi in sorted(intervals):
                if lo > end:
                    break
                end = max(end,hi)
            if end < loc['char_end']:
                raise ItemIdentityError('packet_required_source_not_delivered')
