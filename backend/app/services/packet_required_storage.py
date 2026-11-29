"""Lossless storage for the frozen required-source membership and locations."""
from app.services.check_items_contract import ItemIdentityError, digest
from app.services.packet_v2_required_sources import PAIR_VERSION, VERSION as REQUIRED_VERSION, validate_pair_index


SCHEMA = 'packet-required-storage/v1'
PAIR_SCHEMA = 'required-source-rows-packed/v2'
SEQUENCES = ('row_ids', 'read_source_rows', 'missing_source_rows')


def _pack_sequence(values, base, base_set, positions):
    if values == base:
        return None
    present = set(values)
    if (len(present) == len(values) and
            [key for key in base if key in present] == [key for key in values if key in base_set]):
        removed = [positions[key] for key in base if key not in present]
        inserted = [[index, positions[key]] for index, key in enumerate(values) if key not in base_set]
        if len(removed) + 2 * len(inserted) < len(values):
            return dict(removed=removed, inserted=inserted)
    return [positions[key] for key in values]


def _restore_sequence(stored, base, row_ids):
    if stored is None:
        return list(base)
    if isinstance(stored, list):
        return [row_ids[index] for index in stored]
    removed = {row_ids[index] for index in stored['removed']}
    additions = {position: row_ids[index] for position, index in stored['inserted']}
    kept = iter(key for key in base if key not in removed)
    return [additions[position] if position in additions else next(kept)
        for position in range(len(base) - len(removed) + len(additions))]


def pack_required_sources(required):
    """Record common membership once, with ordered per-object differences."""
    if required and required.get('schema_version') == PAIR_VERSION:
        return _pack_pairs(required)
    if not required or required.get('schema_version') != REQUIRED_VERSION or len(required['rows']) < 256:
        return required
    rows = required['rows']
    positions = {key: index for index, key in enumerate(rows)}
    first = next(iter(required['by_object'].values()), {})
    reasons = first.get('reasons', {})
    reason_codes = {}

    def reason_code(values):
        return reason_codes.setdefault(tuple(values), len(reason_codes))

    bases = {key: values for key, values in first.items() if key in SEQUENCES}
    bases['reasons'] = list(reasons)
    base_sets = {key: set(values) for key, values in bases.items()}
    packed_bases = {}
    sequences = []
    for key, values in bases.items():
        indices = [positions[rid] for rid in values]
        if indices not in sequences:
            sequences.append(indices)
        packed_bases[key] = sequences.index(indices)
    base_reasons = [reason_code(values) for values in reasons.values()]

    packed_objects = {}
    for oid, binding in required['by_object'].items():
        packed_binding = {}
        for key, values in binding.items():
            if key == 'reasons':
                order = _pack_sequence(list(values), bases[key], base_sets[key], positions)
                changes = [[positions[rid], reason_code(reason)]
                    for rid, reason in values.items() if reason != reasons.get(rid)]
                packed_binding[key] = [order, changes]
            elif key in SEQUENCES:
                packed_binding[key] = (_pack_sequence(values, bases[key], base_sets[key], positions)
                    if key in bases else [positions[rid] for rid in values])
            else:
                packed_binding[key] = values
        packed_objects[oid] = packed_binding

    layouts, strings = {}, {}

    def pack_location(location):
        layout, values = [], []
        for key, value in location.items():
            if isinstance(value, str):
                layout.append((key, 'str'))
                values.append(strings.setdefault(value, len(strings)))
            elif key == 'locator' and isinstance(value, dict):
                layout.append((key, 'locator'))
                values.append(pack_location(value))
            else:
                layout.append((key, None))
                values.append(value)
        return [layouts.setdefault(tuple(layout), len(layouts)), *values]

    packed_rows = [[rid, [pack_location(location) for location in locations]] for rid, locations in rows.items()]
    return dict(required, schema_version=SCHEMA, by_object=packed_objects, rows=packed_rows,
        base_sequences=sequences, bases=packed_bases, base_reasons=base_reasons,
        reason_codes=list(reason_codes), location_layouts=list(layouts), location_strings=list(strings))


def restore_required_sources(stored):
    """Restore insertion order and values before the existing proof checks."""
    if stored and stored.get('schema_version') == PAIR_SCHEMA:
        return _restore_pairs(stored)
    if not stored or stored.get('schema_version') != SCHEMA:
        return stored
    row_ids = [rid for rid, _ in stored['rows']]
    bases = {key: [row_ids[index] for index in stored['base_sequences'][reference]]
        for key, reference in stored['bases'].items()}
    reasons = dict(zip(bases['reasons'], stored['base_reasons']))
    codes = stored['reason_codes']
    objects = {}
    for oid, binding in stored['by_object'].items():
        restored = {}
        for key, values in binding.items():
            if key == 'reasons':
                order = _restore_sequence(values[0], bases[key], row_ids)
                changes = {row_ids[index]: reason for index, reason in values[1]}
                restored[key] = {rid: list(codes[changes[rid] if rid in changes else reasons[rid]]) for rid in order}
            elif key in SEQUENCES:
                restored[key] = _restore_sequence(values, bases.get(key, ()), row_ids)
            else:
                restored[key] = values
        objects[oid] = restored

    layouts, strings = stored['location_layouts'], stored['location_strings']

    def restore_location(location):
        layout = layouts[location[0]]
        return {key: strings[value] if kind == 'str' else restore_location(value) if kind == 'locator' else value
            for (key, kind), value in zip(layout, location[1:], strict=True)}

    rows = {rid: [restore_location(location) for location in locations] for rid, locations in stored['rows']}
    storage_fields = ('base_sequences', 'bases', 'base_reasons', 'reason_codes', 'location_layouts', 'location_strings')
    return dict({key: value for key, value in stored.items() if key not in storage_fields},
        schema_version=REQUIRED_VERSION, by_object=objects, rows=rows)


def _pack_pairs(required):
    validate_pair_index(required)
    if len(required['rows']) < 256:
        return required
    checks_by_object = {oid: list(checks) for oid, checks in required['by_pair'].items()}
    flat = [binding for checks in required['by_pair'].values() for binding in checks.values()]
    packed = pack_required_sources(dict(schema_version=REQUIRED_VERSION, rows=required['rows'],
        by_object={str(i): binding for i, binding in enumerate(flat)}))
    # Numeric references preserve both keys independently, including any punctuation.
    packed['schema_version'] = PAIR_SCHEMA
    by_ordinal = packed.pop('by_object')
    packed['packed_bindings'] = list(by_ordinal.values())
    packed['checks_by_object'] = checks_by_object
    return packed


def _restore_pairs(stored):
    try:
        flat = stored['packed_bindings']
        ordered = [(oid, cid) for oid, checks in stored['checks_by_object'].items() for cid in checks]
        if (len(ordered) != len(set(ordered)) or len(ordered) != len(flat)
                or stored.keys() != {'schema_version', 'rows', 'base_sequences', 'bases', 'base_reasons',
                    'reason_codes', 'location_layouts', 'location_strings', 'packed_bindings', 'checks_by_object'}):
            raise ValueError('packet_required_sources_invalid')
        parts = {key: value for key, value in stored.items() if key not in ('packed_bindings', 'checks_by_object')}
        # Pair keys and identity are independent of the shared ordinal codec.
        expanded = restore_required_sources(dict(parts, schema_version=SCHEMA,
            by_object={str(i): binding for i, binding in enumerate(flat)}))
        pairs = {oid: {} for oid in stored['checks_by_object']}
        for i, (oid, cid) in enumerate(ordered):
            pairs[oid][cid] = expanded['by_object'][str(i)]
        result = dict(schema_version=PAIR_VERSION, by_pair=pairs, rows=expanded['rows'])
        if digest(_pack_pairs(result)) != digest(stored):
            raise ValueError('packet_required_sources_invalid')
        return result
    except (IndexError, KeyError, StopIteration, TypeError, ValueError) as exc:
        raise ItemIdentityError('packet_required_sources_invalid') from exc
