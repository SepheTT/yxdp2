"""One frozen membership result for reads, page unions and missing-input owners."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError

VERSION = 'required-source-rows/v1'
PAIR_VERSION = 'required-source-rows/v2'


def pair_bindings(required):
    if required.get('schema_version') != PAIR_VERSION:
        raise ItemIdentityError('packet_required_sources_invalid')
    return {(oid, cid): binding for oid, checks in required['by_pair'].items()
            for cid, binding in checks.items()}


def material_row_ids(material, *, fixed):
    if material['kind'] != 'source_row':
        return []
    if not fixed:
        return material['object_ids']
    row_id = material.get('row_id')
    if not isinstance(row_id, str) or not row_id.startswith('rs_') or len(row_id) <= 3:
        raise ItemIdentityError('packet_fixed_source_row_identity_invalid')
    return [row_id]


def select_pairs(snapshot, rows, dependencies):
    locations, objects = {}, {}
    known = {row['row_id']: row for row in rows}
    for obj in snapshot['objects']:
        oid = obj['object_id']
        members = {member['row_id'] for member in obj['members']}
        checks = {}
        for cid in snapshot['check_ids']:
            reasons = {rid: ['object_original'] for rid in sorted(members)}
            for rid, modes in sorted(dependencies.get((oid, cid), {}).items()):
                reasons.setdefault(rid, []).extend(mode for mode in modes if mode not in reasons.get(rid, []))
            for rid in reasons:
                if rid not in known:
                    raise ItemIdentityError('packet_fixed_source_row_identity_invalid')
                locations[rid] = row_locations(known[rid])
            checks[cid] = dict(row_ids=sorted(reasons), reasons=reasons)
        objects[oid] = checks
    result = dict(schema_version=PAIR_VERSION, by_pair=objects, rows=dict(sorted(locations.items())))
    if not dependencies.keys() <= pair_bindings(result).keys():
        raise ItemIdentityError('packet_required_sources_invalid')
    return result


def validate_pair_index(required):
    bindings = pair_bindings(required)
    rows = required['rows']
    expected = set()
    for binding in bindings.values():
        ids = binding['row_ids']
        if (len(ids) != len(set(ids)) or set(binding['reasons']) != set(ids)
                or not set(ids) <= rows.keys()):
            raise ItemIdentityError('packet_required_sources_invalid')
        expected.update(ids)
        completion_fields = {'read_source_rows', 'missing_source_rows', 'complete'}
        if completion_fields & binding.keys():
            if not completion_fields <= binding.keys() or type(binding['complete']) is not bool:
                raise ItemIdentityError('packet_required_sources_invalid')
            read, missing = binding['read_source_rows'], binding['missing_source_rows']
            if (len(read) != len(set(read)) or len(missing) != len(set(missing))
                    or set(read) & set(missing) or set(read) | set(missing) != set(ids)
                    or missing and binding['complete']):
                raise ItemIdentityError('packet_required_sources_invalid')
    if expected != rows.keys():
        raise ItemIdentityError('packet_required_sources_invalid')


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


def page_scope(required, targets):
    if required.get('schema_version') == PAIR_VERSION:
        bindings = pair_bindings(required)
        pairs = [tuple(pair) for pair in targets]
        if len(set(pairs)) != len(pairs) or not set(pairs) <= bindings.keys():
            raise ItemIdentityError('packet_required_sources_invalid')
        selected, wanted = {}, set()
        for oid, cid in pairs:
            binding = bindings[oid, cid]
            selected.setdefault(oid, {})[cid] = deepcopy(binding)
            wanted.update(binding['row_ids'])
        scoped = dict(schema_version=PAIR_VERSION, by_pair=selected,
                      rows={rid: deepcopy(required['rows'][rid]) for rid in sorted(wanted)})
        validate_pair_index(scoped)
        return scoped
    object_ids = targets
    if required.get('schema_version') != VERSION or not set(object_ids) <= set(required['by_object']):
        raise ItemIdentityError('packet_required_sources_invalid')
    bindings = {oid:deepcopy(required['by_object'][oid]) for oid in object_ids}
    wanted = {rid for binding in bindings.values() for rid in binding['row_ids']}
    return dict(schema_version=VERSION, by_object=bindings,
        rows={rid:deepcopy(required['rows'][rid]) for rid in sorted(wanted)})


def validate_delivery(required, mapping, *, pairs=None):
    """Prove every required source interval, rather than only a row's presence."""
    fixed = required.get('schema_version') == PAIR_VERSION
    if fixed:
        validate_pair_index(required)
        indexed = pair_bindings(required)
        if pairs is None or set(map(tuple, pairs)) != indexed.keys() or len(pairs) != len(indexed):
            raise ItemIdentityError('packet_required_sources_invalid')
        bindings = indexed.values()
        by_row = {}
        for pair, binding in indexed.items():
            for rid in binding['row_ids']:
                by_row.setdefault(rid, []).append(list(pair))
    elif required.get('schema_version') == VERSION:
        bindings = required['by_object'].values()
    else:
        raise ItemIdentityError('packet_required_sources_invalid')
    if any(b.get('complete') is False for b in bindings):
        raise ItemIdentityError('packet_required_source_not_delivered')
    wanted = {rid for b in bindings for rid in b['row_ids']}
    if wanted != set(required['rows']):
        raise ItemIdentityError('packet_required_sources_invalid')
    delivered = {}
    for material in mapping.values():
        for rid in material_row_ids(material, fixed=fixed):
            if fixed and (rid not in by_row or material.get('source_pairs') != by_row[rid]):
                raise ItemIdentityError('packet_required_sources_invalid')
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
                        and (not fixed or _same_location(loc, source))
                        and source['end']-source['start'] == len(material['text'])):
                    intervals.append((source['start'],source['end']))
            end = loc['char_start']
            for lo,hi in sorted(intervals):
                if lo > end:
                    break
                end = max(end,hi)
            if end < loc['char_end']:
                raise ItemIdentityError('packet_required_source_not_delivered')


def _same_location(location, source):
    locator = location.get('locator') or {}
    seen = source.get('locator') or {}
    return all(seen.get(key) == value for key, value in locator.items()
               if key not in ('start', 'end', 'detail_start', 'detail_end'))
