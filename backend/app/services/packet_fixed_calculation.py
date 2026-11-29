"""Bind confirmed calculation slots to exact fields of an authorized MDA snapshot."""
from collections import defaultdict
from copy import deepcopy
import json
import re
from urllib.parse import quote, urlencode

from app.core.database import loads_json
from app.services.check_items_contract import ItemIdentityError, digest
from app.services.fixed_calculation import CalculationPlan, SelectStep, SumStep, execute
from app.services.patient_record_his_mapping import LABELS, map_fields

ORDER_TYPES = frozenset({'MEDICATION', 'TREATMENT'})
ORDER_FIELDS = frozenset(LABELS) | {'data_source'}
DOSE_PARTS = {'dose_number': 'decimal', 'dose_unit': 'unit'}
DOSE = re.compile(r'[ \t]*([0-9]+(?:\.[0-9]+)?)[ \t]*([^0-9\s.,，。;；:：]+)[ \t]*')
DISCHARGE = re.compile(r'(?<!\\)"discharge_date"[ \t\r\n]*:[ \t\r\n]*"([^"\\]*)"')


def validate_declaration(plan, preparation, source_rows, check_ids):
    """The packet adapter permits only fields with an exact native reader."""
    parsed = CalculationPlan.model_validate(plan)
    scopes = {scope['id']: scope for scope in preparation['source_sets']}
    selections = {typ for selection in source_rows['selections'] for typ in selection['data_types']}
    if (not any(delivery.object_source for delivery in parsed.deliveries)
            or any(not set(delivery.check_ids) <= set(check_ids) for delivery in parsed.deliveries)
            or any(scope.get('exact_names_ref') or scope.get('field_value_sets') for scope in scopes.values())
            or any(selection.get('raw_projection') or selection.get('exact_names')
                   or selection.get('field_value_sets') for selection in source_rows['selections'])
            or not selections or not selections <= ORDER_TYPES or source_rows.get('pdf_tables')
            or any(preparation.get(key) for key in ('calculations', 'classifications', 'scope_annotation', 'columns'))):
        raise ItemIdentityError('packet_fixed_calculation_declaration_invalid')
    for slot in parsed.sources:
        scope = scopes.get(slot.source_scope_ref)
        if not scope:
            raise ItemIdentityError('packet_fixed_calculation_scope_invalid')
        types = set(scope['data_types'])
        fields = {field.source_field for field in slot.fields.values()}
        if types == {'CASE_INFO'}:
            valid = fields == {'discharge_date'} and all(
                mapping.type == 'date' and mapping.role == 'fallback' for mapping in slot.fields.values())
        else:
            allowed_types = {
                'order_start_date': {'date'}, 'order_end_date': {'date'}, 'execution_date': {'date'},
                'frequency': {'text', 'coefficient'},
                **{field: {kind} for field, kind in DOSE_PARTS.items()},
            }
            valid = (bool(types) and types <= selections and fields <= ORDER_FIELDS | DOSE_PARTS.keys()
                     and all(mapping.type in allowed_types.get(mapping.source_field, {'text'})
                             for mapping in slot.fields.values()))
        if not valid:
            raise ItemIdentityError('packet_fixed_calculation_field_invalid')
    _validate_summary_scope(parsed, scopes)
    return parsed


def validate_narrative_selectors(checks):
    if any(selector.get('record_source') for check in checks
           for selector in check['input_scope'].get('fields') or []):
        raise ItemIdentityError('packet_fixed_calculation_narrative_unsupported')


def requires_frozen_inputs(options):
    return bool((options.get('_packet_execution') or {}).get('fact_preparation', {}).get('calculation_plan'))


def validate_run_input(row, options):
    if requires_frozen_inputs(options) and options.get('_packet_run_input_hash') != digest(
            loads_json(row['inputs_json'], {})):
        raise ItemIdentityError('packet_run_input_drift')


def _validate_summary_scope(plan, scopes):
    object_step = next(delivery.step_id for delivery in plan.deliveries if delivery.object_source)
    steps = {step.id: step for step in plan.steps}
    segment_steps = {step.id for step in plan.steps if step.op == 'group_segments'}
    source_types = {slot.id: set(scopes[slot.source_scope_ref]['data_types']) for slot in plan.sources}

    def member_types(step_id):
        while step_id in steps:
            # An interval's other input supplies an endpoint, not members.
            step_id = steps[step_id].input_refs[0]
        return source_types[step_id]

    object_types = member_types(object_step)
    for delivery in plan.deliveries:
        step = steps[delivery.step_id]
        if not isinstance(step, SumStep):
            continue
        refs = set(step.input_refs)
        segments = refs & segment_steps
        if (segments and refs != {object_step}) or any(not member_types(ref) & object_types for ref in refs):
            raise ItemIdentityError('packet_fixed_calculation_summary_scope_invalid')


def assert_catalog_access(conn, version, *, user_id, run_purpose):
    from app.services.patient_record_run_context import load_user
    from app.services.per_check_packet_contract import object_value
    from app.services.runtime_capability_catalog_service import assert_packet_v2_catalog_selection
    allowed_to_validate = run_purpose == 'studio_eval' and load_user(conn, user_id).role == 'admin'
    if not assert_packet_v2_catalog_selection(object_value(version, 'skill_config'), privileged=allowed_to_validate):
        raise ItemIdentityError('packet_admin_trial_required')


def source_binding(context, frozen):
    return digest(dict(run_id=frozen['run_id'], snapshot_hash=frozen['snapshot_hash'],
        source={key: context[key] for key in ('user_id', 'encounter_id', 'version_id', 'parse_run_id',
            'structure_id', 'source_kind', 'file_sha256', 'manifest_ref')}))


def _slice(location, unit, start, end):
    unit_start = location['locator']['detail_start']
    unit_end = unit_start + len(unit['full_text'])
    lo, hi = max(start, unit_start), min(end, unit_end)
    return dict(location, char_start=lo-unit_start, char_end=hi-unit_start) if lo < hi else None


def _located_field(row, detail, units, value, start, end):
    locations = []
    pieces = []
    for original in row['sources']:
        unit = units.get(original['unit_id'])
        if unit is None:
            return None
        if location := _slice(original, unit, start, end):
            positions = (location['char_start'], location['char_end'])
            excerpt = unit['full_text'][slice(*positions)]
            pieces.append((original['locator']['detail_start'] + positions[0], excerpt))
            location['field_text_hash'] = digest(excerpt)
            locations.append(location)
    joined = []
    cursor = start
    for lo, text in sorted(pieces):
        if lo != cursor:
            return None
        joined.append(text)
        cursor += len(text)
    if cursor != end or ''.join(joined) != value or detail['data_content'][start:end] != value:
        return None
    return dict(value=value, locations=locations)


def _discharge_field(row, detail, units):
    value = (detail.get('data_json') or {}).get('discharge_date')
    text = detail['data_content']
    try:
        original = json.loads(text)
    except (ValueError, TypeError):
        return None
    matches = list(DISCHARGE.finditer(text))
    if (not isinstance(value, str) or not isinstance(original, dict) or original.get('discharge_date') != value
            or len(matches) != 1 or matches[0][1] != value):
        return None
    return _located_field(row, detail, units, value, *matches[0].span(1))


def _order_fields(row, detail, units, names):
    fields = {}
    literal_names = names & LABELS.keys()
    if names & DOSE_PARTS.keys():
        literal_names.add('dose')
    values, positions, _ = map_fields(detail, literal_names)
    for name, value in values.items():
        position = positions.get(name)
        original = (_located_field(row, detail, units, value, position['detail_start'], position['detail_end'])
                    if position else None)
        if name in names:
            fields[name] = original or dict(value=value)
        if original and name == 'dose' and (match := DOSE.fullmatch(value)):
            for index, part in enumerate(DOSE_PARTS, 1):
                if part in names:
                    start, end = match.span(index)
                    result = _located_field(row, detail, units, match[index],
                        start + position['detail_start'], end + position['detail_start'])
                    if result:
                        fields[part] = result
    if 'data_source' in names and detail['data_type'] in ORDER_TYPES and detail.get('data_source') and row['sources']:
        # MDA validates the envelope on read. The original row locates that envelope's owner.
        fields['data_source'] = dict(value=detail['data_source'], locations=row['sources'])
    return fields


def _native_inputs(enumeration, snapshot, plan, preparation, checkpoint):
    scopes = {scope['id']: scope for scope in preparation['source_sets']}
    details = {detail['id']: detail for detail in snapshot['payload'].data}
    units = {unit['unit_id']: unit for unit in snapshot['units']}
    identity = enumeration['identity']
    inputs, permitted_rows = {}, {}
    for slot in plan.sources:
        scope = scopes[slot.source_scope_ref]
        kinds = set(scope['data_types'])
        names = {field.source_field for field in slot.fields.values()}
        frozen_rows = []
        for row in enumeration['all_rows']:
            checkpoint()
            oid = row['row_id']
            if row['data_type'] not in kinds:
                continue
            detail = details[row['detail_id']]
            fields = {}
            if row['verified']:
                if row['data_type'] == 'CASE_INFO':
                    located = _discharge_field(row, detail, units)
                    if located is not None:
                        fields['discharge_date'] = located
                else:
                    fields = _order_fields(row, detail, units, names)
            frozen_rows.append(dict(row_id=oid, fields={alias: fields[field.source_field]
                for alias, field in slot.fields.items() if field.source_field in fields}))
            if row['data_type'] == 'CASE_INFO':
                # Dependency evidence exposes exactly the endpoint, never the containing case summary.
                permitted_rows[oid] = dict(row, raw_fields={},
                    sources=fields.get('discharge_date', {}).get('locations', []))
            else:
                permitted_rows[oid] = row
        inputs[slot.id] = dict(material_id=identity['version_id'], version=digest(identity), scope=slot.source_scope_ref,
                               complete=enumeration['complete'], rows=frozen_rows)
    return inputs, permitted_rows


def _object_key(identity, step_id, output):
    if output['gaps']:
        natural_key = ['pending', output['member_ids']]
    else:
        natural_key = [output['group'], output.get('start'), output.get('end'), output['member_ids']]
    return 'seg_' + digest([identity, step_id, natural_key])[:32]


def prepare(enumeration, snapshot, frozen, checkpoint):
    """Run before freezing the denominator; keep raw row membership independent."""
    proof = deepcopy(enumeration['identity'])
    preparation = frozen['fact_preparation']
    plan = validate_declaration(preparation['calculation_plan'], preparation, frozen['source_rows'],
                                [check['check_id'] for check in frozen['checks']])
    inputs, rows = _native_inputs(enumeration, snapshot, plan, preparation, checkpoint)
    outputs, _, core_receipt = execute(plan, inputs, checkpoint=checkpoint)
    object_delivery = next(delivery for delivery in plan.deliveries if delivery.object_source)
    object_step = object_delivery.step_id
    objects, view_outputs, pair_reasons, blocked = {}, {}, defaultdict(dict), {}
    frozen_outputs = outputs[object_step]
    by_member = defaultdict(list)
    for segment in frozen_outputs:
        checkpoint()
        for member in segment['member_ids']:
            by_member[member].append(segment)
    summaries = defaultdict(list)
    for delivery in plan.deliveries:
        if delivery.projection != 'summary':
            continue
        for value in outputs[delivery.step_id]:
            checkpoint()
            if 'member_ids' not in value and value.get('segment_output_id'):
                summaries[delivery.step_id, value['segment_output_id']].append(value)
                continue
            if not value.get('member_ids'):
                continue
            owners = []
            for segment in by_member[value['member_ids'][0]]:
                checkpoint()
                if _owns_summary(value, segment):
                    owners.append(segment['output_id'])
                    if len(owners) > 1:
                        break
            if len(owners) == 1:
                summaries[delivery.step_id, owners[0]].append(value)
    for output in frozen_outputs:
        checkpoint()
        oid = _object_key(proof, object_step, output)
        if oid in objects:
            raise ItemIdentityError('packet_fixed_calculation_object_identity_invalid')
        members = [deepcopy(rows[rid]) for rid in output['member_ids']]
        known_group = [str(value) for value in output['group'].values() if value is not None]
        name = ' · '.join(known_group) or '待核对的来源条目'
        if output.get('start'):
            name += f"（{output['start']} 至 {output['end']}）"
        gaps = [gap['code'] for gap in output['gaps']]
        originals = {digest(location): location for row in members for location in row['sources']}
        objects[oid] = dict(entry_id=oid, name=name, source_role='source_row',
            source_status='unknown' if gaps else 'included', members=members, raw_fields={},
            sources=list(originals.values()), issues=gaps)
        for cid in [check['check_id'] for check in frozen['checks']]:
            if gaps:
                blocked[oid, cid] = list(gaps)
        delivered = {}
        for delivery in plan.deliveries:
            if delivery.projection == 'summary':
                applicable = summaries[delivery.step_id, output['output_id']]
            else:
                applicable = [value for value in outputs[delivery.step_id] if _applies(value, output, delivery)]
            if not applicable:
                for cid in delivery.check_ids:
                    blocked.setdefault((oid, cid), []).append('calculation_output_unavailable')
            for value in applicable:
                view = _view_output(value, delivery)
                if value.get('segment_output_id') == output['output_id'] and any(
                        'by_day' in item for item in view['value'].get('items', {}).values()):
                    view['reader_segment'] = output['output_id']
                delivered[view['output_id']] = view
                for cid in delivery.check_ids:
                    binding = pair_reasons[oid, cid]
                    for witness in view['evidence']:
                        binding.setdefault(witness['row_id'], []).append('fixed_calculation:'+delivery.step_id)
                    if view['gaps']:
                        blocked.setdefault((oid, cid), []).extend(gap['code'] for gap in view['gaps'])
        view_outputs[oid] = delivered
    receipt = dict(schema_version=core_receipt['schema_version'], run_id=frozen['run_id'],
        skill_id=frozen['skill_id'], skill_version_id=frozen['skill_version_id'], source_identity=proof,
        plan_hash=core_receipt['plan_hash'],
        core_hash=core_receipt['receipt_hash'], core_receipt=core_receipt, outputs=view_outputs,
        object_mapping_hash=digest({oid:[row['row_id'] for row in obj['members']] for oid, obj in objects.items()}),
        gaps=[dict(object_id=oid, check_id=cid, codes=list(dict.fromkeys(codes)))
              for (oid, cid), codes in blocked.items()])
    if not objects:
        steps = {step.id: step for step in plan.steps}
        upstream = steps[steps[object_step].input_refs[0]].input_refs[0]
        if isinstance(selection := steps.get(upstream), SelectStep):
            receipt['empty_scope'] = _empty_scope(selection, plan.author_rules, core_receipt, inputs, rows)
    receipt['receipt_hash'] = digest(receipt)
    return dict(objects=objects, source_rows=list(rows.values()), receipt=receipt, by_pair=dict(pair_reasons))


def _empty_scope(selection, author_rules, receipt, inputs, rows):
    decisions = receipt['steps'][selection.id]['decisions']
    counts = {state: sum(item['decision'] == state for item in decisions)
              for state in ('include', 'exclude', 'pending')}
    rules = selection.params.rules
    numbers = {rule.id: i for i, rule in enumerate(rules, 1)}
    examples, seen = [], set()
    declared_names = {term.value for rule in rules for term in rule.all_of
                      if term.field == 'name' and isinstance(term.value, str)}
    source = inputs.get(selection.input_refs[0], {})
    fields_by_row = {row['row_id']: row['fields'] for row in source.get('rows', [])}
    candidates = []
    for item in decisions:
        if item['decision'] == 'include':
            continue
        fields = fields_by_row.get(item['row_id'], {})
        name, route = (fields.get(key, {}) for key in ('name', 'route'))
        if not name.get('locations') or not isinstance(name.get('value'), str):
            continue
        name = name['value']
        route = route.get('value') if route.get('locations') else None
        related = any(text in name or name in text for text in declared_names)
        candidates.append((not related, rows[item['row_id']]['source_order'], name, route, item))
    for _, _, name, route, item in sorted(candidates, key=lambda candidate: candidate[:2]):
        key = (name, route, item['decision'], tuple(item['matched_rules']))
        if key in seen:
            continue
        seen.add(key)
        examples.append(dict(name=name[:500], route=route[:200] if route else None,
            decision=item['decision'], matched=[numbers[key] for key in item['matched_rules']]))
        if len(examples) == 5:
            break
    return dict(counts=counts, examples=examples, unmatched=selection.params.unmatched,
        quotes=[author_rules[key].quote for key in selection.author_rule_refs],
        rules=[dict(number=numbers[rule.id], decision=rule.decision,
                    conditions=[term.model_dump() for term in rule.all_of]) for rule in rules])


def _owns_summary(value, segment):
    members = set(value['member_ids'])
    return (bool(members) and members <= set(segment['member_ids'])
            and all(segment['group'][field] == group for field, group in value['group'].items()
                    if field in segment['group'])
            and all(set(rows) <= set(segment['daily_members'].get(day, ()))
                    for day, rows in value['daily_members'].items()))


def _applies(value, segment, delivery):
    if delivery.object_source:
        return value['output_id'] == segment['output_id']
    if 'row_id' in value:
        return value['row_id'] in segment['member_ids']
    return bool(set(value.get('dates') or ()) & set(segment.get('dates') or ()))


def _view_output(value, delivery):
    # Row values include metadata unrelated to one calculation. Public values
    # are allowlisted again at the presentation boundary, after delivery proof.
    keys = ('group', 'dates', 'start', 'end', 'occurrences', 'occurrences_by_date', 'daily_members',
            'discontinuities', 'items', 'comparisons', 'status')
    return dict(output_id=value['output_id'], step_id=delivery.step_id, check_ids=delivery.check_ids,
                value={key: deepcopy(value[key]) for key in keys
                       if key in value and (key != 'daily_members' or delivery.projection != 'summary')},
                evidence=deepcopy(value['evidence']), gaps=deepcopy(value['gaps']))


def verify_receipt(expected, adopted):
    if (not isinstance(adopted, dict) or adopted.get('receipt_hash') != expected['receipt_hash']
            or digest({k:v for k,v in adopted.items() if k != 'receipt_hash'}) != expected['receipt_hash']):
        raise ItemIdentityError('packet_fixed_calculation_receipt_mismatch')


def stopped_preparation(snapshot, calculation, reason):
    from app.services.packet_v2_required_sources import pair_bindings, select_pairs
    required = select_pairs(snapshot, calculation['source_rows'], calculation['by_pair'])
    for binding in pair_bindings(required).values():
        binding.update(read_source_rows=[], missing_source_rows=list(binding['row_ids']), complete=False)
    receipt = calculation['receipt']
    blocked = [dict(object_id=gap['object_id'], check_id=gap['check_id'],
        code='packet_fixed_calculation_incomplete', gaps=[dict(code=code) for code in gap['codes']])
        for gap in receipt['gaps']]
    return dict(scope={}, host_pairs=[], coverage=dict(source_enumeration=snapshot['source_enumeration'],
        preparation_complete=False, gaps=[dict(code=reason)]), required_sources=required,
        fixed_calculation_receipt=receipt), blocked


def materials_for(receipt):
    """An unsent item references its output instead of duplicating the receipt."""
    return [dict(kind='fixed_calculation', object_ids=[oid], check_ids=output['check_ids'],
                 output_id=output_id, receipt_hash=receipt['receipt_hash'], text='')
            for oid, outputs in receipt['outputs'].items() for output_id, output in outputs.items()
            if not output['gaps']]


def _field_refs(witness, mapping, pairs):
    from app.services.packet_v2_required_sources import _same_location
    loc = witness['location']
    intervals = []
    for ref, material in mapping.items():
        if material['kind'] != 'source_row' or material.get('row_id') != witness['row_id']:
            continue
        source = material['source']
        if (loc['unit_id'] == source.get('unit_id') and _same_location(loc, source)
                and source.get('citation_eligible') is not False
                and source['end']-source['start'] == len(material['text'])
                and all(pair in material['source_pairs'] for pair in pairs)
                and source['start'] < loc['char_end'] and loc['char_start'] < source['end']):
            intervals.append((source['start'], source['end'], ref))
    refs = []
    seen = []
    cursor = loc['char_start']
    for start, end, ref in sorted(intervals):
        if start > cursor:
            break
        if min(end, loc['char_end']) > cursor:
            upper = min(end, loc['char_end'])
            seen.append(mapping[ref]['text'][cursor-start:upper-start])
            cursor = upper
            refs.append(ref)
    if cursor < loc['char_end']:
        raise ItemIdentityError('packet_fixed_calculation_witness_not_delivered')
    if 'field_text_hash' in loc and digest(''.join(seen)) != loc['field_text_hash']:
        raise ItemIdentityError('packet_fixed_calculation_witness_literal_mismatch')
    return refs


def public_value(output, refs_by_row):
    value = output['value']
    public = {k: deepcopy(value[k]) for k in ('group', 'dates', 'start', 'end', 'occurrences',
              'occurrences_by_date', 'discontinuities', 'status') if k in value}
    if 'daily_members' in value:
        public['daily_sources'] = {day: sorted({ref for rid in rids for ref in refs_by_row.get(rid, ())})
                                   for day, rids in value['daily_members'].items()}
    for section in ('items', 'comparisons'):
        if section in value:
            public[section] = {key:{k:deepcopy(item[k]) for k in ('value', 'unit', 'by_day', 'difference', 'relation')
                              if k in item} for key, item in value[section].items()}
    return public


def bind_material(material, mapping, receipt, pairs):
    oid, = material['object_ids']
    value = receipt.get('outputs', {}).get(oid, {}).get(material['output_id'])
    if (material['receipt_hash'] != receipt['receipt_hash'] or value is None or value['gaps']
            or value['output_id'] != material['output_id'] or value['check_ids'] != material['check_ids']):
        raise ItemIdentityError('packet_fixed_calculation_receipt_mismatch')
    bound_pairs = [list(pair) for pair in pairs if pair[0] == oid and pair[1] in value['check_ids']]
    if not bound_pairs:
        raise ItemIdentityError('packet_fixed_calculation_pair_invalid')
    refs_by_row = defaultdict(set)
    witnesses = []
    for witness in value['evidence']:
        refs = _field_refs(witness, mapping, bound_pairs)
        witnesses.append(dict(witness, evidence_refs=refs))
        refs_by_row[witness['row_id']].update(refs)
    materials_by_row = defaultdict(set)
    for ref, source in mapping.items():
        if source['kind'] == 'source_row' and all(pair in source['source_pairs'] for pair in bound_pairs):
            materials_by_row[source['row_id']].add(ref)
    result = public_value(value, materials_by_row)
    text = json.dumps(dict(step=value['step_id'], result=result,
        evidence_refs=sorted({ref for refs in refs_by_row.values() for ref in refs})),
        ensure_ascii=False, separators=(',', ':'))
    return dict(material, text=text, text_hash=digest(text), fixed_pairs=bound_pairs, fixed_witnesses=witnesses)


def witness_fragments(material, mapping):
    """Project the exact slices after the caller has verified every witness."""
    fragments = {}
    for witness in material['fixed_witnesses']:
        location = witness['location']
        cursor = location['char_start']
        for ref in witness['evidence_refs']:
            original = mapping[ref]
            source = original['source']
            end = min(source['end'], location['char_end'])
            quote = original['text'][cursor - source['start']:end - source['start']]
            fragments.setdefault((ref, cursor, end), dict(
                source_ref=source['source_ref'], wire_ref=ref, role='object_original', quote=quote,
                document_name=source.get('document_name', ''), start=cursor, end=end,
                **{key: deepcopy(source[key]) for key in (
                    'page_no', 'unit_id', 'locator', 'record_document_id', 'row_no', 'representation',
                    'source_kind', 'original_page_url', 'original_source_url') if key in source}))
            cursor = end
    return list(fragments.values())


def validate_bound_material(material, mapping, pairs, receipt_hash, receipt=None):
    if material.get('receipt_hash') != receipt_hash or not material.get('fixed_pairs'):
        raise ItemIdentityError('packet_fixed_calculation_receipt_mismatch')
    oid, = material['object_ids']
    target = [list(pair) for pair in pairs if pair[0] == oid and pair[1] in material['check_ids']]
    if target != material['fixed_pairs']:
        raise ItemIdentityError('packet_fixed_calculation_pair_invalid')
    for witness in material['fixed_witnesses']:
        if witness['evidence_refs'] != _field_refs(witness, mapping, target):
            raise ItemIdentityError('packet_fixed_calculation_witness_not_delivered')
    if receipt is not None and material != bind_material(material, mapping, receipt, pairs):
        raise ItemIdentityError('packet_fixed_calculation_receipt_mismatch')


def _reader_member_url(encounter_id, location, identity):
    loc = location.get('locator') or {}
    if (not encounter_id or not loc.get('detail_id') or not location.get('unit_id')
            or not identity.get('parse_run_id') or not identity.get('version_id')
            or any(loc.get(key) != identity.get(key) for key in ('version_id', 'parse_run_id'))):
        return None
    query = urlencode(dict(version=identity['version_id'], parse=identity['parse_run_id'],
                            detail=loc['detail_id'], unit=location['unit_id']))
    return '/patient-records/' + quote(encounter_id, safe='') + '?' + query


def reader_calculation(receipt, objects, encounter_id):
    """Allowlisted view of the calculation and its members, without host row handles."""
    projected = []
    for obj in objects:
        oid = obj['object_id']
        outputs, urls, source_indices = [], [], {}
        members = {row['row_id']: row for row in obj['members']}
        parts = receipt['outputs'][oid]
        for part in parts.values():
            value = public_value(part, {})
            value.pop('daily_sources', None)
            original = parts[part['reader_segment']] if part.get('reader_segment') in parts else part
            if daily := original['value'].get('daily_members'):
                value['daily_member_counts'] = {day: len(rids) for day, rids in daily.items()}
                locations = defaultdict(list)
                for witness in part['evidence']:
                    locations[witness['row_id']].append(witness['location'])
                for rid, row in members.items():
                    if row['verified']:
                        locations[rid].extend(row['sources'])
                indices = {}
                for rid in dict.fromkeys(rid for member_ids in daily.values() for rid in member_ids):
                    for location in locations.get(rid, []):
                        url = _reader_member_url(encounter_id, location, receipt['source_identity'])
                        if url:
                            index = source_indices.setdefault(url, len(urls))
                            if index == len(urls):
                                urls.append(url)
                            indices[rid] = index
                            break
                value['daily_member_indices'] = {
                    day: [indices[rid] for rid in rids if rid in indices] for day, rids in daily.items()}
            outputs.append(dict(step_id=part['step_id'], check_ids=part['check_ids'], value=value,
                gaps=list(dict.fromkeys(gap['code'] for gap in part['gaps']))))
        projected.append(dict(object_id=oid, name=obj['name'],
            members=[digest(['calculation-member', row['row_id']]) for row in obj['members']],
            member_count=len(obj['members']), member_urls=urls, outputs=outputs))
    return dict(material=digest(receipt['source_identity']), objects=projected, empty_scope=receipt.get('empty_scope'))
