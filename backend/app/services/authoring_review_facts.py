"""Read-only facts for an authorized workspace preview."""
from app.services.authoring_annotation_service import locate_quote
from app.services.authoring_workspace_core import self_edit_anchors
from app.services.skill_reference_scope_service import digest


def source_fact(source, ref=None):
    quote = source.get('quote') or source.get('excerpt') or ''
    locator = {key: source[key] for key in (
        'document_id', 'doc_id', 'record_document_id', 'file_id', 'version_id', 'parse_run_id',
        'chunk_id', 'unit_id', 'unit_key', 'page_no', 'page', 'start', 'end',
        'section', 'section_name', 'section_key', 'document_version_id', 'row', 'cell_ref', 'column_name',
    ) if source.get(key) is not None}
    nested = source.get('locator')
    if isinstance(nested, dict):
        for key in ('section', 'section_name', 'section_key', 'version_id', 'document_version_id',
                    'page', 'page_no', 'start', 'end', 'unit_id', 'unit_key'):
            if key in nested:
                locator.setdefault(key, nested[key])
    elif isinstance(nested, str) and nested:
        locator['locator'] = nested
    if not locator:
        locator = {'quote': quote} if quote else {}
    return dict(key=digest([locator, quote]) if locator else '', quote=quote, ref=ref or source.get('source_ref'),
                page=source.get('page_no') or source.get('page') or locator.get('page_no') or locator.get('page'),
                name=source.get('document_name') or '',
                locator=locator)


def requirement(text, candidates, *, scoped):
    """An instruction label or generated locator alone never proves an original quote."""
    found = []
    for quote in dict.fromkeys(candidates):
        if not quote or not quote.strip():
            continue
        position = locate_quote(text, quote, platform=True)
        if position.status == 'unique' and scoped:
            found.append(dict(text=quote, start=position.start_utf16, end=position.end_utf16,
                              status='exact'))
        elif position.status != 'missing' or scoped:
            found.append(dict(text=quote, status='related'))
    return found


def requirements(conn, adapter, version, shape, text, unit_id, *, verified_version=True):
    if not version:
        return []
    scopes = adapter.self_edit_scopes(version, shape, text, unit_id)
    # The writing description outside every section is offered for editing, not cited as a unit's rule.
    scopes.pop(getattr(adapter, 'OVERVIEW_KEY', None), None)
    instructions = adapter.self_edit_instructions(conn, version, set(scopes))
    candidates = []
    for target, scope in scopes.items():
        _, instruction = instructions.get(target, ('', ''))
        for quote, _, _ in self_edit_anchors(text, target, scope).values():
            if quote in instruction:
                candidates.append(quote)
    # General instructions, including a table format rule, do not identify a check.
    scoped = (verified_version and unit_id is not None and adapter.KEY in ('record-checking', 'table-checking')
              and set(scopes) == {unit_id.rsplit(':', 1)[-1]} and 'grouping' not in scopes)
    return requirement(text, candidates, scoped=scoped)


def delivery_fact(kind, entries=(), *, complete=False):
    return dict(kind=kind, entries=list(entries), complete=complete)


def _window_originals(window):
    start, text = window.get('start'), window.get('text')
    if type(start) is not int or not isinstance(text, str):
        return []
    return [text[left - start:right - start] for left, right in window.get('sent_ranges') or ()
            if start <= left < right <= start + len(text)]


def _delivery_label(source):
    name = source.get('document_name') or source.get('doc_title') or ''
    location = source.get('location') or {}
    if isinstance(location, dict) and type(location.get('row')) is int:
        return f"{name} 第 {location['row']} 行".strip()
    return name


def _windows(windows):
    return [dict(ref=window['source_ref'], ranges=window['sent_ranges'],
                 page=window.get('page_no') or (window.get('locator') or {}).get('page_no')
                 or (window.get('source') or {}).get('page_no'),
                 label=_delivery_label(window.get('source') or {}),
                 locator=source_fact(window.get('source') or {})['locator'],
                 _originals=_window_originals(window))
            for window in windows if window.get('source_ref') and window.get('actually_sent') is True
            and window.get('sent_ranges')]


def document_delivery(trace, *, complete=False, run_id=None):
    # A tool return can be acquired without appearing in the next model request.
    entries = {}
    steps = list(trace.get('steps') or ())
    if run_id and (snapshot := trace.get('document_delivery_snapshot')):
        from app.services.knowledge_source_projection_service import validate_delivery_snapshot

        try:
            sealed = validate_delivery_snapshot(snapshot, run_id)
        except (KeyError, TypeError, ValueError):
            pass
        else:
            steps.append(dict(sealed, step='document_delivery_snapshot'))
    for step in steps:
        if step.get('step') == 'document_delivery_snapshot':
            for entry in _windows(step.get('windows') or ()):
                stored = entries.setdefault(entry['ref'], dict(ref=entry['ref'], ranges=[], _originals=[]))
                stored['page'] = entry.get('page') or stored.get('page')
                stored['label'] = entry.get('label') or stored.get('label')
                if entry.get('locator'):
                    stored['locator'] = entry['locator']
                for field in ('ranges', '_originals'):
                    stored[field].extend(value for value in entry[field] if value not in stored[field])
        elif step.get('step') == 'document_delivery_actual_send':
            for entry in step.get('windows') or ():
                ref = entry.get('source_ref')
                if not ref or entry.get('start') is None or entry.get('end') is None:
                    continue
                span = [entry['start'], entry['end']]
                ranges = entries.setdefault(ref, dict(ref=ref, ranges=[], _originals=[]))['ranges']
                if span not in ranges:
                    ranges.append(span)
    return delivery_fact('document', entries.values(), complete=bool(entries) and complete)


def _packet_delivery(conn, row, report):
    from app.services import workflow_v2_iteration_store as packet_store
    from app.services.common_result_exit_service import verify_submission
    from app.services.knowledge_source_projection_service import validate_delivery_snapshot
    from app.services.packet_v2_input import validate_manifest
    from app.services.per_check_packet_service import packet_seal_input

    run_id, version_id = row['run_id'], row['skill_version_id']
    result = {}
    persisted = {(item['object_id'], item['check_id']): item for item in report.get('items', ())}
    for item, resource, saved in packet_store.packet_proof_items(conn, run_id):
        try:
            submission = saved['submission']
            if not verify_submission(submission, run_id=run_id, version_id=version_id,
                                     original_input=packet_seal_input(item, resource), check_input=True):
                continue
            body = submission['output_object']
            if body['delivery_hash'] != digest(saved['delivery']):
                continue
            windows = validate_delivery_snapshot(saved['delivery'], run_id)['windows']
            if body.get('schema_version') == 'check_packet_result/v2':
                manifests = {}
                for answer in body['items']:
                    pair = answer['object_id'], answer['check_id']
                    adopted = persisted.get(pair, {})
                    req = answer.get('request_id')
                    manifest = body['requests'][req]['manifest']
                    if (list(pair) not in resource['target_pairs'] or list(pair) not in manifest['target_pairs']
                            or answer.get('adoption_status') != 'adopted' or adopted.get('adoption_status') != 'adopted'
                            or adopted.get('request_id') != req
                            or adopted.get('sent_manifest_hash') != manifest['manifest_hash']
                            or answer.get('sent_manifest_hash') != manifest['manifest_hash']
                            or answer.get('raw_answer') != adopted.get('raw_answer')):
                        continue
                    if req not in manifests:
                        validate_manifest(manifest)
                        manifests[req] = {entry['ref']: entry for entry in manifest['entries']}
                    entries = []
                    for ref, entry in manifests[req].items():
                        material = manifest['host_map'][ref]
                        objects, checks = material.get('object_ids') or [], material.get('check_ids') or []
                        if objects and pair[0] not in objects and material.get('wire_kind') != 'background_row':
                            continue
                        if checks and pair[1] not in checks:
                            continue
                        spans = entry.get('fragments') or [entry]
                        source = material.get('source') or {}
                        entries.append(dict(ref=ref, ranges=[[span['start'], span['end']] for span in spans],
                            page=source.get('page_no'), label=_delivery_label(source), shared=checks != [pair[1]],
                            locator=source_fact(source)['locator'],
                            _originals=[material['text']] if isinstance(material.get('text'), str) else [],
                            coordinate='request'))
                    result[pair] = delivery_fact('packet_v2', entries)
            else:
                pair = resource['object']['object_id'], resource['check']['check_id']
                if pair in persisted:
                    result[pair] = delivery_fact('packet_v1', _windows(windows))
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            continue
    return result

def _basis(sources):
    return [fact for source in sources if (fact := source_fact(source))['quote']]


def _authorized_writing_basis(refs, read_excerpt):
    result = {}
    for ref, source in refs.items():
        quote = source.get('quote') or source.get('excerpt')
        if not quote and read_excerpt:
            quote = read_excerpt(source)
        result[ref] = source_fact({**source, 'quote': quote or ''}, ref)
    return result


def _document_row_keys(rows):
    from collections import Counter

    candidates = []
    for row in rows:
        identities = {}
        for field, cell in row['cell_claims'].items():
            value = cell.get('text')
            # Use the same material anchors for both submission shapes.
            cites = [(len(source['quote']), anchor) for source in row['citations']
                    if value and value in (source.get('quote') or '')
                    and (anchor := source.get('unit_key') or source.get('unit_id'))]
            if cell.get('state') == 'verified' and cites:
                shortest = min(size for size, _ in cites)
                identities[field] = digest([field, value, sorted({anchor for size, anchor in cites if size == shortest})])
        candidates.append(identities)
    counts = Counter(value for identities in candidates for value in identities.values())
    # Prefer a common discriminator for the row set. The exact value is backed
    # by the same material locator, even when two rows share a citation anchor.
    common = set.intersection(*(set(identities) for identities in candidates)) if candidates else set()
    field = next((name for name in sorted(common)
                  if all(counts[identities[name]] == 1 for identities in candidates)), None)
    ids = Counter(row['unit_id'] for row in rows)
    # Each key also names the field it came from ('' for the runtime's own row id).
    return [(None, None) if ids[row['unit_id']] != 1 else (row['unit_id'], '') if row.get('pairable')
            else (identities.get(field), field if field in identities else None)
            for row, identities in zip(rows, candidates)]


def _document_rows(units):
    for row in units:
        if 'cell_claims' in row:
            citations = row.get('citations') or [source for cell in row['cell_claims'].values()
                                                 for source in cell.get('citations') or ()]
            yield dict(row, citations=citations)
        elif row.get('cells'):
            yield dict(row, citations=row.get('citations') or [], basis_scope='row',
                       cell_claims={field: dict(text=value, state=row['state'])
                                    for field, value in row['cells'].items()})


def align_rows(reference, projected, *, skip=()):
    """Pair one trial's document rows with the reference trial's rows on the same material.

    One whole-group rule, no local matching: an identity (the runtime's own row id, or a field
    the author did not ask to change) qualifies when its values are unique on both sides and
    cover every row of the smaller side. If every qualifying identity gives the same pairing,
    use it. If none qualifies or they disagree, pair by order only when both sides have the
    same number of rows, and say so. Rows left over show as added or unmatched.
    """
    def rows(items):
        grouped = {}
        for key, item in items.items():
            if '_field' in item:
                grouped.setdefault(item['_row_index'], {})[item['_field']] = (key, item)
        return [grouped[index] for index in sorted(grouped)]

    def identity(fields, name):
        item = next(iter(fields.values()))[1]
        if name is None:
            return item['_row_key'] if item.get('_key_field') == '' else None
        return fields[name][1]['value'].strip() if name in fields else None

    ref_rows, own_rows = rows(reference), rows(projected)
    if not ref_rows or not own_rows:
        return projected
    candidates = []
    for name in (None, *sorted({field for fields in (*ref_rows, *own_rows) for field in fields} - set(skip))):
        left, right = [identity(fields, name) for fields in ref_rows], [identity(fields, name) for fields in own_rows]
        smaller, larger = sorted((left, right), key=len)
        if (None not in left + right and len(set(left)) == len(left) and len(set(right)) == len(right)
                and set(smaller) <= set(larger)):
            pairing = {index: left.index(value) for index, value in enumerate(right) if value in left}
            if pairing not in candidates:
                candidates.append(pairing)
    # Identities that disagree leave the program unable to tell; never pick one silently.
    pairs, by_order = (candidates[0], False) if len(candidates) == 1 else ({}, False)
    if len(candidates) != 1 and len(ref_rows) == len(own_rows):
        pairs, by_order = dict(enumerate(range(len(own_rows)))), True
    result = {key: item for key, item in projected.items() if '_field' not in item}
    # An unmatched row must not meet a reference row through a key nobody vouched for.
    taken = {key for fields in ref_rows for key, _ in fields.values()}
    for index, fields in enumerate(own_rows):
        target = ref_rows[pairs[index]] if index in pairs else {}
        for field, (key, item) in fields.items():
            aligned = target[field][0] if field in target else key if key not in taken else f'{key}:unmatched'
            result[aligned] = dict(item, scope=aligned, _raw_key=key, _aligned=field in target,
                                   **({'paired_by_order': True} if by_order else {}))
    return result


def _check_object_keys(snapshot):
    table = snapshot.get('table_ref') or {}
    table_rows = table.get('row_indices') or []
    objects = snapshot.get('objects') or []
    keys = {}
    if table.get('item_key') and table_rows and all(type(row) is int for row in table_rows):
        keys[table['item_key']] = ('table', table.get('sheet'), sorted(table_rows))
    for obj in objects:
        object_id = obj.get('object_id')
        locator = obj.get('object_locator') or obj.get('locator') or {}
        locator = locator if isinstance(locator, dict) else {}
        rows = obj.get('row_indices') or locator.get('row_indices')
        if object_id in keys:
            continue
        if rows and all(type(row) is int for row in rows):
            keys[object_id] = ('rows', sorted(rows))
        elif type(obj.get('row_no')) is int:
            keys[object_id] = ('row', obj['row_no'])
        elif type(locator.get('row_no')) is int:
            keys[object_id] = ('row', locator['row_no'])
        elif obj.get('unit_id') and obj.get('page_no'):
            keys[object_id] = ('unit', obj['page_no'], obj['unit_id'])
        elif object_id:
            keys[object_id] = ('object', object_id)
    return keys


def _item(scope, label, value, basis=(), **fields):
    return dict(scope=scope, label=label, value=value, basis=list(basis), item_name=fields.pop('item_name', label), **fields)


def items(adapter_key, preview, units, *, read_excerpt=None, check_snapshot=None):
    """Stable material-local groups. Position-only prose spans are display units only."""
    view = preview.get('result_view') or {}
    packet = preview.get('workspace_result') or {}
    output = preview.get('output_object') or {}
    refs = _authorized_writing_basis(view.get('refs') or {}, read_excerpt)
    result = {}
    if adapter_key in ('record-checking', 'table-checking'):
        report = packet if 'items' in packet else output
        snapshot = check_snapshot or report.get('coverage_snapshot') or {}
        if adapter_key == 'table-checking' and report.get('table_ref'):
            snapshot = dict(snapshot, table_ref=report['table_ref'])
        object_keys = _check_object_keys(snapshot)
        raw_items = {(item['object_id'], item['check_id']): item for item in report.get('items', [])
                     if 'object_id' in item and 'check_id' in item}
        duplicate_keys = set()
        for unit in units:
            object_id, check_id = unit['unit_id'].rsplit(':', 1)
            raw = raw_items.get((object_id, check_id))
            if not raw:
                continue
            part = unit['reader_parts']
            object_key = object_keys.get(object_id, ('object', object_id))
            key = 'check:' + digest([object_key, check_id])
            # Calculated checks keep their originals on the witnesses the reader shows.
            basis = _basis(source for citation in raw.get('basis') or ()
                           for source in (citation, *(citation.get('calculation_witnesses') or ())))
            if key in result:
                first = result.pop(key)
                first_key = f"{key}:{first['unit_id']}"
                result[first_key] = dict(first, scope=first_key, pairable=False)
                duplicate_keys.add(key)
            if key in duplicate_keys:
                key = f"{key}:{unit['unit_id']}"
                pairable = False
            else:
                pairable = True
            result[key] = _item(key, f"{part['name']} · {part['label']}", unit['text'], basis,
                unit_id=unit['unit_id'], status=part['status'], object_id=object_id, check_id=check_id,
                item_name=part['label'], pairable=pairable, _comparison_text=part['conclusion'])
    elif adapter_key == 'document-file':
        labels = {field['key']: field['label'] for field in view.get('fields') or ()}
        document_rows = list(_document_rows(output.get('units') or []))
        for index, (row, (object_key, key_field)) in enumerate(zip(document_rows, _document_row_keys(document_rows)), 1):
            row_basis = _basis(row['citations'])
            basis_scope = row.get('basis_scope', 'item')
            for field, cell in row['cell_claims'].items():
                basis = row_basis if basis_scope == 'row' else _basis(cell.get('citations') or ())
                key = (f'field:{object_key}:{field}' if object_key else
                       f'field:unpaired:{preview.get("run_id", "")}:{row["unit_id"]}:{index}:{field}')
                label = labels.get(field, field)
                result[key] = _item(key, f'{index} · {label}', cell.get('text') or '',
                    basis, unit_id=row['unit_id'], pairable=object_key is not None, basis_scope=basis_scope,
                    item_name=label, _row_key=object_key or row['unit_id'], _row_basis=row_basis,
                    _field=field, _row_index=index, _key_field=key_field)
    if result:
        return result
    by_id = {}
    for unit in units:
        unit_id = unit['unit_id']
        scope = unit_id.rsplit(':', 1)[0] if adapter_key == 'record-writing' else unit_id
        by_id.setdefault(scope, []).append(unit)
    writing = {section['key']: section for section in (output.get('record_writing') or {}).get('sections', [])}
    chain = packet.get('report') or output
    workflow_steps = chain.get('steps', [])
    sections = {section['key']: section for section in view.get('sections') or ()}
    batch_entries = {}
    if adapter_key == 'fixed-workflow':
        from app.services.workspace_workflow_result import chain_unit_id, preview_entries
        declared = [chain_unit_id(step['key']) for step in workflow_steps]
        batch_entries = dict(preview_entries(preview))
    else:
        declared = sections
    for scope in dict.fromkeys([*by_id, *declared]):
        group = by_id.get(scope, [])
        section = sections.get(scope, {})
        parts = []
        if all(isinstance(unit.get('reader_parts', []), list) for unit in group):
            for unit in group:
                for part in unit.get('reader_parts', []):
                    if not isinstance(part, dict):
                        continue
                    ids, text = part.get('source_ids') or [], part['text']
                    claim = dict(text=text, unit_id=unit['unit_id'], basis=[refs[ref] for ref in ids if ref in refs])
                    if adapter_key == 'record-writing':
                        # The reader appends this exact suffix to verified sentences.
                        claim['body'] = text.removesuffix(f"【出处：{'、'.join(ids)}】") if ids else text
                    parts.append(claim)
        basis = list({ref: refs[ref] for unit in group for ref in unit['source_ids'] if ref in refs}.values())
        completion = writing.get(scope, {})
        comparison_fields = {}
        if adapter_key == 'fixed-workflow':
            from app.services.workspace_workflow_result import _chain_entries, chain_unit_id
            step = next((step for step in workflow_steps if chain_unit_id(step['key']) == scope), {})
            if step:
                section = {'title': step['title']}
                completion = {'completed': step['state'] == 'complete'}
                value_sources = chain.get('sources') or {}
                parts = [dict(text=text, unit_id=scope, basis=[source_fact(value_sources[ref], ref) for ref in ids
                                               if ref in value_sources]) for text, ids in _chain_entries(step)]
                basis = list({source['key']: source for part in parts for source in part['basis']}.values())
            elif scope in batch_entries:
                parts, pending = [], []
                for texts, sources in batch_entries[scope]:
                    pending.extend(texts)
                    # Lines without originals of their own read as the heading of the next cited entry.
                    if basis := _basis(sources):
                        parts.append(dict(text='\n'.join(pending), unit_id=scope, basis=basis))
                        pending = []
                if pending:
                    parts.append(dict(text='\n'.join(pending), unit_id=scope, basis=[]))
                basis = list({source['key']: source for part in parts for source in part['basis']}.values())
            if step or scope in batch_entries:
                # Compare the text each card shows; its originals are compared as page and quote pairs.
                comparison_fields['_comparison_text'] = '\n'.join(part['text'] for part in parts)
        delivered = bool(group) and completion.get('completed') is not False and completion.get('status') not in (
            'missing', 'not_delivered', 'not_started', 'undelivered', 'failed')
        key = f'part:{scope}'
        result[key] = _item(key, section.get('title') or scope, '\n'.join(unit['text'] for unit in group),
            basis, delivered=delivered, unit_id=group[0]['unit_id'] if len(group) == 1 else None,
            claims=parts, unit_ids=[unit['unit_id'] for unit in group], **comparison_fields)
        if adapter_key == 'record-writing':
            result[key]['writing'] = True
            if (gap := view.get('name_list_coverage')) and gap.get('section_key') == scope:
                # The evaluated section owns the list hits nobody could confirm were evaluated.
                result[key]['name_list_gap'] = dict(section_title=gap['section_title'],
                    uncovered=list(gap['uncovered']), undelivered=list(gap['undelivered']))
            paragraphs = []
            for index, unit in enumerate(group, 1):
                claims = [part for part in parts if part['unit_id'] == unit['unit_id']]
                citations = [refs[ref] for ref in unit['source_ids'] if ref in refs and refs[ref]['quote']]
                paragraphs.append(_item(key, f"{result[key]['label']} · 第 {index} 段", unit['text'], citations,
                    delivered=delivered, unit_id=unit['unit_id'], claims=claims,
                    item_name=result[key]['label'], writing=True))
            result[key]['paragraphs'] = paragraphs
    return result


def _marker_delivery(trace, item, report, run_id):
    """Read narrow delivery ledgers only where their owning coordinates match."""
    steps = trace.get('steps') or []
    object_id = item.get('object_id')
    for step in reversed(steps):
        if step.get('step') == 'material_medication_lookup':
            attached = [dict(ref=section.get('section_name'), label=section.get('section_name'), page=section.get('page_no'))
                        for drug in step.get('drugs', []) if object_id in (drug.get('entry_ids') or [])
                        for section in drug.get('delivered_sections') or ()]
            if attached:
                return delivery_fact('ledger', attached)
    common = document_delivery(trace, run_id=run_id)
    if common['entries']:
        mode = report.get('execution_mode')
        if mode in ('per_check_packet/v1', 'per_check_packet/v2', 'one_shot/v1'):
            return delivery_fact('unavailable')
        common['kind'] = 'checker' if report.get('check_runner_report') else 'whole_run'
        return common
    return delivery_fact('unavailable')


def _one_shot_calls(conn, row):
    from app.core.database import fetch_one, loads_json
    from app.services.common_result_exit_service import verify_submission

    binding = (loads_json(row.get('options_json'), {}) or {}).get('_table_object_binding') or {}
    if not binding.get('parent_run_id') or not binding.get('item_key'):
        return {}
    iteration = fetch_one(conn, """SELECT attempts_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND item_key=%s AND profile='user_table_review/v1'""",
        (binding['parent_run_id'], binding['item_key']))
    for attempt in reversed(loads_json((iteration or {}).get('attempts_json'), []) or []):
        if attempt.get('child_run_id') != row['run_id']:
            continue
        state = attempt.get('table_one_shot') or {}
        if verify_submission(state.get('final') or {}, run_id=row['run_id'], version_id=row['skill_version_id']):
            return state.get('calls') or {}
    return {}


def _one_shot_delivery(calls, row, item, trace):
    import json

    from app.services.knowledge_source_projection_service import validate_delivery_snapshot
    from app.services.tool_runtime.document_delivery import DocumentDelivery, envelope, nodes

    pair = item['object_id'], item['check_id']
    observed = {step.get('payload_hash'): step.get('windows') or () for step in trace.get('steps') or ()
                if step.get('step') == 'document_delivery_actual_send'}
    entries = []
    seen = set()
    for phase in ('first', 'repair'):
        call = calls.get(phase) or {}
        if phase == 'repair' and not any(tuple(target[:2]) == pair for target in call.get('pairs', [])):
            continue
        try:
            windows = {window['source_ref']: window for window in
                       validate_delivery_snapshot(call['delivery'], row['run_id'])['windows']}
            payloads = [json.loads(message['content']) for category, message in call['material']['prepared']['parts']
                        if category != 'structure' and message.get('role') in ('user', 'tool')]
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        for payload in payloads:
            payload_hash = DocumentDelivery.digest(payload)
            if payload_hash in seen:
                continue
            seen.add(payload_hash)
            scoped = {source['source_ref']: source.get('check_ids') or member.get('check_ids')
                      for member in nodes(payload) if (source := envelope(member)).get('source_ref')
                      and (source.get('check_ids') or member.get('check_ids'))}
            for sent in observed.get(payload_hash, ()):
                ref = sent.get('source_ref')
                window = windows.get(ref) or {}
                source = window.get('source') or {}
                checks = scoped.get(ref) or source.get('check_ids') or []
                if (checks and pair[1] not in checks) or source.get('object_id') not in (None, pair[0]):
                    continue
                left, right = sent.get('start'), sent.get('end')
                if type(left) is int and type(right) is int and any(
                        start <= left < right <= end for start, end in window.get('sent_ranges') or ()):
                    entries.extend(dict(entry, phase=phase, shared=len(checks) != 1)
                                   for entry in _windows([dict(window, sent_ranges=[[left, right]])]))
    return delivery_fact('one_shot', entries) if entries else None


def _writing_delivery(writing, sections, row, *, resolve, segments=None):
    from app.services.material_blocks.record_writing import writing_checkpoint_valid, windowed_writing_present

    if not writing_checkpoint_valid(writing, run_id=row['run_id'], version_id=row['skill_version_id']):
        return delivery_fact('unavailable')
    windowed = windowed_writing_present(writing)
    reading = writing.get('reading') or {}
    full = (not windowed and reading.get('mode') == 'full_bound_source'
            and reading.get('manifest_complete') is True
            and reading.get('total_chars', 0) > 0
            and reading.get('delivered_chars') == reading['total_chars'])
    claims = writing.get('source_claims') or {}
    entries = {}
    for part in writing.get('generation_parts', ()):
        if part.get('section_key') not in sections:
            continue
        if segments is not None and windowed and not any(
            part.get('output_start', -1) <= segment['start'] <= segment['end'] <= part.get('output_end', -1)
            for segment in segments
        ):
            continue
        if part.get('sent') is not True or part.get('sent_body_hash') != part.get('body_hash') or not part.get('request_hashes'):
            continue
        # Every non-windowed section request uses the same full batch of record
        # originals. References returned by a tool are not covered by that proof.
        aliases = [ref for ref, claim in claims.items() if claim.get('source_kind') == 'record'] if full else part.get('input_refs') or ()
        for ref in aliases:
            claim = claims.get(ref) or {}
            loc = (writing.get('sources') or {}).get(ref) or {}
            bounds = claim.get('subrange') or {}
            if claim.get('navigation_only') or not all(type(bounds.get(k)) is int for k in ('start', 'end')):
                continue
            canonical = resolve(claim)
            entries[ref] = dict(ref=ref, ranges=[[bounds['start'], bounds['end']]],
                page=canonical.get('page_no') or loc.get('page_no'),
                label=_delivery_label(canonical), locator=source_fact(canonical)['locator'],
                _originals=[canonical['excerpt']] if canonical.get('excerpt') else [])
    return delivery_fact('writing' if entries else 'unavailable', entries.values(), complete=bool(entries) and full)


def _run_trace(row):
    from app.core.database import loads_json

    if not row or row['process_cleared_at']:
        return {}
    saved = loads_json(row['trace_json'], {}) or {}
    if 'steps' in saved or 'document_delivery_snapshot' in saved:
        return saved
    return saved.get('agent_trace') or loads_json(row['agent_trace_json'], {}) or {}


def _read_child_trace(conn, child_run_id, run_id, user_id):
    from app.core.database import fetch_one

    child = fetch_one(conn, """SELECT trace_json,agent_trace_json,process_cleared_at FROM general_runs
        WHERE run_id=%s AND user_id=%s AND parent_run_id=%s""", (child_run_id, user_id, run_id))
    return _run_trace(child)


def _object_delivery(conn, row, report, user_id):
    from app.core.database import fetch_all
    from app.services.record_per_object_fanout import NODE, PROFILE

    if report.get('execution_mode') != PROFILE or row['process_cleared_at']:
        return {}
    children = fetch_all(conn, '''SELECT item_key,child_run_id FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s AND iteration_node_id=%s AND status='success' ''',
        (row['run_id'], PROFILE, NODE))
    deliveries = {}
    for link in children:
        trace = _read_child_trace(conn, link['child_run_id'], row['run_id'], user_id)
        common = document_delivery(trace, run_id=link['child_run_id'])
        if common['entries']:
            deliveries[link['item_key']] = dict(common, kind='object')
    return deliveries


def _material_texts(conn, material, user_id):
    """Unit texts of the exact file revision the trial read, through the owner's own file access."""
    from fastapi import HTTPException
    from app.services.ordinary_file_material import open_material

    try:
        opened = open_material(conn, file_id=material['material_id'], user_id=user_id)
    except (HTTPException, OSError, ValueError, KeyError, TypeError):
        return {}
    if opened.manifest()['material_revision'] != material.get('material_revision'):
        return {}
    return {unit.key: unit.text for unit in opened.units}


def _file_delivery(conn, attempt, preview, trace, user_id):
    from app.services.tool_runtime.ordinary_file_submission import full_coverage

    coverage = (preview.get('output_object') or {}).get('coverage') or {}
    complete = bool(coverage) and full_coverage(coverage)
    delivery = document_delivery(trace, complete=complete, run_id=attempt['run_id'])
    if any(entry.get('_originals') for entry in delivery['entries']):
        return delivery
    # Ordinary file runs keep only hashes of what was sent; the sealed coverage names the
    # units and ranges, and the same file revision still holds their text.
    units = [unit for unit in coverage.get('units', ()) if unit.get('sent_ranges')]
    texts = _material_texts(conn, attempt.get('material') or {}, user_id) if units else {}
    entries = [dict(ref=unit['unit_key'], page=unit.get('page_no'), ranges=unit['sent_ranges'],
                    _originals=[texts[unit['unit_key']][start:end] for start, end in unit['sent_ranges']]
                    if unit['unit_key'] in texts else [])
               for unit in units]
    if not entries:
        return delivery
    return delivery_fact('document', entries, complete=complete)


def run_facts(conn, adapter, attempt, preview, units, *, user_id):
    if adapter.KEY != 'record-writing':
        return _run_facts(conn, adapter, attempt, preview, units, user_id=user_id)
    from app.services.patient_record_bound_snapshot import launch_reading_session

    # Every citation of a writing run re-resolves against the same bound record.
    # One read session loads its snapshot once instead of once per citation, as
    # the publish gate does; ownership, source and version checks still run.
    with launch_reading_session(conn, attempt['run_id']):
        return _run_facts(conn, adapter, attempt, preview, units, user_id=user_id)


def _run_facts(conn, adapter, attempt, preview, units, *, user_id):
    from app.core.database import fetch_one, loads_json
    from app.services.patient_record_access import saved_writing_excerpt_reader
    from app.services.patient_record_bound_snapshot import active, reading_session
    from app.services.patient_record_result_contract import _record_ref

    row = fetch_one(conn, '''SELECT run_id,skill_version_id,status,trace_json,agent_trace_json,output_object_json,
        process_cleared_at,options_json
        FROM general_runs WHERE run_id=%s AND skill_version_id=%s''', (attempt['run_id'], attempt['version_id']))
    if not row:
        return {}
    raw_report = loads_json(row['output_object_json'], {}) or {}
    trace = _run_trace(row)
    projector = saved_writing_excerpt_reader(conn, user_id, raw_report)
    check_snapshot = raw_report.get('coverage_snapshot') or {}
    if (check_snapshot.get('run_id'), check_snapshot.get('skill_version_id')) != (row['run_id'], row['skill_version_id']):
        check_snapshot = None
    projected = items(adapter.KEY, preview, units, read_excerpt=projector, check_snapshot=check_snapshot)
    packet = {}
    if not row['process_cleared_at'] and raw_report.get('execution_mode') in ('per_check_packet/v1', 'per_check_packet/v2'):
        try:
            packet = _packet_delivery(conn, row, raw_report)
        except (KeyError, TypeError, ValueError, OSError):
            pass
    one_shot = _one_shot_calls(conn, row) if adapter.KEY == 'table-checking' and not row['process_cleared_at'] else {}
    object_deliveries = _object_delivery(conn, row, raw_report, user_id)
    writing = raw_report.get('record_writing') or {}
    originals = {}

    def resolve(claim):
        key = digest(claim)
        if key not in originals:
            locator = dict(source_ref=claim.get('source_ref'), subrange=claim.get('subrange'))
            canonical, _ = _record_ref(conn, row['run_id'], locator) if claim.get('source_kind') == 'record' else (None, None)
            if canonical is None and claim.get('source_kind') == 'record' and active() is not None:
                # The shared session only saves repeated loads; a citation it cannot
                # resolve gets the original full check, so results never differ.
                with reading_session(None):
                    canonical, _ = _record_ref(conn, row['run_id'], locator)
            originals[key] = canonical or {}
        return originals[key]
    children = {part['node_id']: part for part in (preview.get('result_completion') or {}).get('parts') or ()
                if part.get('child_run_id') and part.get('node_id')}
    file_delivery = _file_delivery(conn, attempt, preview, trace, user_id) if adapter.KEY == 'document-file' else None
    for item in projected.values():
        kind = adapter.KEY
        if kind == 'document-file':
            item['delivery'] = file_delivery
        elif kind == 'record-writing':
            section = item['scope'].removeprefix('part:')
            if row['process_cleared_at']:
                item['delivery'] = delivery_fact('unavailable')
            else:
                item['delivery'] = _writing_delivery(writing, (section, None), row, resolve=resolve)
                unit_deliveries = {}
                for unit_id in item.get('unit_ids', ()):
                    parts = [part['text'] for part in item['claims'] if part['unit_id'] == unit_id and part['text'].strip()]
                    segments = [segment for segment in writing.get('segments') or ()
                                if segment.get('section_key') == section and segment.get('text')
                                and any(part.startswith(segment['text']) for part in parts)]
                    unit_deliveries[unit_id] = _writing_delivery(writing, (section, None), row,
                                                               resolve=resolve, segments=segments)
                item['unit_deliveries'] = unit_deliveries
        elif kind == 'fixed-workflow':
            child = children.get(item['scope'].removeprefix('part:').removesuffix(':deliverable'))
            child_trace = _read_child_trace(conn, child['child_run_id'], attempt['run_id'], user_id) if child else {}
            delivery = document_delivery(child_trace, run_id=child['child_run_id'] if child else None)
            item['delivery'] = dict(delivery, kind='workflow_step' if delivery['entries'] else 'unavailable')
        elif 'object_id' in item:
            pair = item['object_id'], item['check_id']
            item['delivery'] = (packet.get(pair) or _one_shot_delivery(one_shot, row, item, trace)
                                or object_deliveries.get(item['object_id'])
                                or _marker_delivery(trace, item, raw_report, row['run_id']))
        else:
            item['delivery'] = delivery_fact('unavailable')
        for paragraph in item.get('paragraphs', ()):
            paragraph['delivery'] = item.get('unit_deliveries', {}).get(paragraph['unit_id'], item['delivery'])
    return projected


def selected_items(projected, unit_id):
    for key, item in projected.items():
        if unit_id is not None and 'paragraphs' in item:
            for part in item['paragraphs']:
                if part['unit_id'] == unit_id:
                    yield part['unit_id'], part
        elif unit_id is None or item.get('unit_id') == unit_id or unit_id in item.get('unit_ids', ()):
            yield key, item


def public_result(item, *, include_delivery=False):
    if item is None:
        return None
    fields = ('label', 'value', 'basis', 'unit_id', 'basis_scope', 'status', 'item_name')
    result = {field: item[field] for field in fields if field in item}
    if item.get('claims'):
        result['claims'] = [dict(text=part.get('body', part['text']), basis=part['basis'], unit_id=part['unit_id'])
                            for part in item['claims']]
    if '_row_basis' in item:
        result['row_basis'] = item['_row_basis']
    if include_delivery and (delivery := item.get('delivery')):
        entries = []
        for entry in delivery['entries']:
            original = next((text.strip() for text in entry.get('_originals', ()) if text.strip()), '')
            if original:
                entries.append(dict({key: value for key, value in entry.items() if not key.startswith('_')},
                                    excerpt=original[:40] + ('…' if len(original) > 40 else '')))
        result['delivery'] = dict(delivery, entries=entries)
    return result


def mark_facts(projected, unit_id):
    return [dict(public_result(item, include_delivery=True), key=key)
            for key, item in selected_items(projected, unit_id)]
