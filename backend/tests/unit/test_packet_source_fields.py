"""Literal source metadata reaches the real packet builder; no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.support import packet_v2 as samples
from app.services import packet_v2_input as inputs, patient_record_snapshots as sources
from app.services.check_items_contract import digest, ItemIdentityError
from app.services.packet_v2_contract import bound_content
from app.services.packet_v2_background import dumps, encode, publics, serialize_spans


def projection(data_type='SYNTHETIC', field='data_source', container='envelope'):
    return dict(schema_version='source-fields/v1', description_sha256='a' * 64,
        bindings={data_type: {field: dict(container=container, field=field)}})


def metadata(row, value, *, field='data_source', container='envelope', present=True):
    entry = dict(container=container, field=field, present=present)
    if present:
        entry['value'] = value
    return dict(data_type=row['data_type'], detail_id=row['detail_id'], fields={field: entry})


def wire(*, modern=True, projected=True):
    f = samples.frozen(modern=modern, projected=projected)
    f['source_field_projection'] = projection()
    rows = [samples.row(n) for n in range(1, 3)]
    for row, value in zip(rows, ('LONGTERM_ORDER', 'TEMPORARY_ORDER')):
        row['source_fields'] = metadata(row, value)
    s = samples.snapshot(rows)
    s['packet_v2'] = bound_content(f)
    s['snapshot_hash'] = digest({k: v for k, v in s.items() if k != 'snapshot_hash'})
    p = samples.preparation(rows)
    p['source_field_rows'] = {r['row_id']: deepcopy(r['source_fields']) for r in rows}
    for row, material in zip(rows, p['materials']):
        material['source_fields'] = deepcopy(row['source_fields'])
        material['source_row_identity'] = {k:row[k] for k in ('data_type', 'detail_id')}
        material['source']['locator'] = dict(detail_id=row['detail_id'])
    return f, s, p, rows


def refresh(manifest, body):
    """Refresh transport hashes only, as an attacker of the public JSON could."""
    content, spans = serialize_spans(body)
    messages = json.loads(manifest['serialized_messages'])
    messages[1]['content'] = content
    manifest['serialized_messages'] = dumps(messages)
    manifest['messages_hash'] = digest(manifest['serialized_messages'])
    decoded = {p['ref']: (p, paths) for p, paths in publics(body)}
    for entry in manifest['entries']:
        _, paths = decoded[entry['ref']]
        if manifest['schema_version'] == 'sent_manifest/v1':
            lo, hi = spans[paths[0]]
            entry.update(start=lo, end=hi, serialized_hash=digest(content[lo:hi]))
        else:
            entry['fragments'] = [dict(path=list(path), message_index=1,
                start=spans[path][0], end=spans[path][1],
                serialized_hash=digest(content[slice(*spans[path])])) for path in paths]
    manifest['manifest_hash'] = digest({k: v for k, v in manifest.items() if k != 'manifest_hash'})


def original_rows(data_type, values, field, container):
    details, raw, units = [], [], []
    for index, value in enumerate(values):
        did, uid = 'detail-' + str(index), 'unit-' + str(index)
        fields = dict(name='甲', date='2026-01-01', kind='x', amount=index)
        envelope = dict(id=did, data_type=data_type, data_source='ORIGINAL_ENVELOPE', data_json=deepcopy(fields))
        if value != '__MISSING__':
            (envelope if container == 'envelope' else fields)[field] = deepcopy(value)
        envelope['data_json'] = deepcopy(fields)
        detail = dict(id=did, data_type=data_type, data_source=envelope.get('data_source'),
            data_json=fields, visit_date='2026-01-01', source_order=index, decode_status='decoded_object')
        details.append(detail)
        raw.append(envelope)
        units.append(dict(unit_id=uid, full_text='名称：甲\n原始正文：合成记录' + str(index),
            source=dict(locator=dict(detail_id=did, manifest_sha256='synthetic-manifest'))))
    return dict(manifest=dict(version_id='synthetic-record', parse_run_id='synthetic-parse', snapshot_sha256='synthetic-snapshot'),
        payload=SimpleNamespace(data=details, raw=dict(data=raw)), units=units), dict(items=[dict(
            document_id='synthetic-structure:one', unit_ids=[u['unit_id'] for u in units])])


class SourceFields(unittest.TestCase):
    def setUp(self):
        self.model = self.enterContext(patch('app.services.general_task_service._call_llm_with_tools',
            side_effect=AssertionError('source projection must not call a model')))
        self.classifier = self.enterContext(patch('app.services.per_check_packet_service._prepare_v2_classifications',
            side_effect=AssertionError('source projection must not classify')))

    def tearDown(self):
        self.assertEqual(self.model.call_count, 0)
        self.assertEqual(self.classifier.call_count, 0)

    def test_verified_field_exclusion_does_not_require_a_renderable_source_unit(self):
        for typ, field in [('MEDICATION', 'order_kind'), ('CHARGE', 'charge_kind'),
                ('LABORATORY', 'specimen_kind')]:
            for case, expected in [('other', 'excluded'), ('open_other', 'excluded'), ('selected', 'unknown'),
                    ('missing', 'unknown'), ('new', 'unknown'), ('conflict', 'unknown'),
                    ('undecoded', 'unknown'), ('exact_name', 'unknown'), ('mixed_name', 'unknown'),
                    ('name_shadow', 'unknown'), ('mixed_unknown', 'unknown')]:
                with self.subTest(data_type=typ, case=case):
                    value = '__MISSING__' if case == 'missing' else 'UNSEEN' if case == 'new' else 'selected' if case == 'selected' else 'other'
                    material, directory = original_rows(typ, [value], field, 'data_json')
                    detail = material['payload'].data[0]
                    detail['visit_date'] = None
                    detail['data_json']['execution_date'] = '2026-01-00'
                    material['payload'].raw['data'][0]['data_json'] = deepcopy(detail['data_json'])
                    material['units'] = []
                    directory['items'][0]['unit_ids'] = []
                    selection = dict(data_types=[typ], name_field='name', source_locator=samples.LOC,
                        field_value_sets={field: dict(values=['selected'], known_values=['selected', 'other'],
                            aliases={}, confirmed=True, source_locator=samples.LOC)})
                    if case == 'conflict':
                        detail['data_json']['data_source'] = 'CONFLICTING_JSON'
                    elif case == 'open_other':
                        selection['field_value_sets'][field]['known_values'] = None
                    elif case == 'undecoded':
                        detail['decode_status'] = 'invalid_json'
                    elif case in ('exact_name', 'mixed_name', 'name_shadow'):
                        if case == 'exact_name':
                            selection.pop('field_value_sets')
                        elif case == 'name_shadow':
                            selection['field_value_sets'] = {'name': dict(values=['甲'], aliases={}, confirmed=True,
                                source_locator=samples.LOC)}
                        selection['exact_names'] = dict(values=['different'], aliases={}, confirmed=True,
                            source_locator=samples.LOC)
                    elif case == 'mixed_unknown':
                        selection['field_value_sets']['missing_field'] = deepcopy(selection['field_value_sets'][field])
                    result = sources.enumerate_source_rows(material, directory, dict(selections=[selection]))
                    row, decision = result['all_rows'][0], result['decisions'][0]
                    self.assertFalse(row['verified'])
                    self.assertEqual(row['sources'], [])
                    self.assertEqual(decision['status'], expected)
                    self.assertEqual(len(result['objects']), 0 if expected == 'excluded' else 1)
                    if expected == 'excluded':
                        self.assertEqual(decision['reason'], 'exact_value_not_selected')
                        self.assertEqual(decision['fields'], [field])


    def test_nonmatching_field_exclusion_ignores_only_an_unselected_date_conflict(self):
        for typ, field in [('MEDICATION', 'order_kind'), ('CHARGE', 'charge_kind'),
                ('LABORATORY', 'specimen_kind')]:
            for case, expected in [('other', 'excluded'), ('selected', 'unknown'), ('missing', 'unknown'),
                    ('new', 'unknown'), ('undecoded', 'unknown'), ('data_source_conflict', 'unknown'),
                    ('data_type_conflict', 'unknown'), ('selected_date_conflict', 'unknown')]:
                with self.subTest(data_type=typ, case=case):
                    value = '__MISSING__' if case == 'missing' else 'UNSEEN' if case == 'new' else 'selected' if case == 'selected' else 'other'
                    material, directory = original_rows(typ, [value], field, 'data_json')
                    detail = material['payload'].data[0]
                    detail['visit_date'] = None
                    detail['data_json'].update(visit_date='2026-01-00', execution_date='2026-01-00')
                    selection = dict(data_types=[typ], name_field='name', source_locator=samples.LOC,
                        field_value_sets={field: dict(values=['selected'], known_values=['selected', 'other'],
                            aliases={}, confirmed=True, source_locator=samples.LOC)})
                    if case == 'undecoded':
                        detail['decode_status'] = 'invalid_json'
                    elif case == 'data_source_conflict':
                        detail['data_json']['data_source'] = 'CONFLICTING_JSON'
                    elif case == 'data_type_conflict':
                        detail['data_json']['data_type'] = 'CONFLICTING_JSON'
                    elif case == 'selected_date_conflict':
                        selection['field_value_sets']['visit_date'] = dict(values=['2026-01-01'],
                            known_values=['2026-01-01', '2026-01-00'], aliases={}, confirmed=True,
                            source_locator=samples.LOC)
                    envelope = material['payload'].raw['data'][0]
                    envelope['visit_date'] = detail['visit_date']
                    envelope['data_json'] = deepcopy(detail['data_json'])
                    result = sources.enumerate_source_rows(material, directory, dict(selections=[selection]))
                    row, decision = result['all_rows'][0], result['decisions'][0]
                    self.assertTrue(all(unit['full_text'] for unit in material['units']))
                    self.assertTrue(row['sources'])
                    self.assertFalse(row['verified'])
                    self.assertEqual(decision['status'], expected)
                    self.assertEqual(len(result['objects']), 0 if expected == 'excluded' else 1)
                    if expected == 'excluded':
                        self.assertEqual(decision['reason'], 'exact_value_not_selected')
                        self.assertEqual(decision['fields'], [field])
                    else:
                        self.assertEqual(decision['reason'], 'source_fields_or_original_unverified')
    def test_declared_literal_metadata_reaches_targets_and_background_without_becoming_text(self):
        f, s, p, rows = wire()
        original = deepcopy(p)
        request = inputs.request(f, s, p, [['o1', 'c1']])
        delivered = list(publics(json.loads(request['messages'][1]['content'])))
        for row, expected_kind in zip(rows, ('target_row', 'background_row')):
            host = next(m for m in request['manifest']['host_map'].values()
                if m['kind'] == 'source_row' and row['row_id'] in m['object_ids'])
            public = next(m for m, _ in delivered if m['ref'] == next(ref for ref, value
                in request['manifest']['host_map'].items() if value is host))
            self.assertEqual(public['kind'], expected_kind)
            self.assertEqual(public.get('source_fields'), row['source_fields'])
            self.assertNotIn('ORDER', public['text'])
            self.assertEqual(host['source']['start'], 0)
            self.assertEqual(host['source']['end'], len(host['text']))
        self.assertEqual(p, original)
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_raw_container_enumeration_and_real_preparation_are_generic_and_lossless(self):
        scenes = [('MEDICATION', 'data_source', 'envelope', ['LONGTERM_ORDER', 'TEMPORARY_ORDER']),
            ('CHARGE', 'source_item_category', 'envelope', ['BILL_A', 'BILL_B', None, '', 'UNSEEN']),
            ('LABORATORY', 'source_specimen', 'data_json', ['SPECIMEN_A', 'SPECIMEN_B', None, '', 'UNSEEN'])]
        for typ, field, container, values in scenes:
            with self.subTest(data_type=typ):
                pr = projection(typ, field, container)
                material, directory = original_rows(typ, values, field, container)
                untouched = deepcopy(material['payload'].raw)
                v = samples.version()
                v['output_schema']['result_contract']['source_rows']['selections'][0]['data_types'] = [typ]
                v['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types'] = [typ]
                with patch.object(sources, 'source_field_projection', return_value=pr):
                    f = samples.frozen(v, modern=True, projected=True)
                self.assertEqual(f['source_field_projection'], pr)
                enumeration = sources.enumerate_source_rows(material, directory, f['source_rows'], source_field_projection=pr)
                rows = enumeration['all_rows']
                s = samples.snapshot(rows, v)
                s['packet_v2'] = bound_content(f)
                s['snapshot_hash'] = digest({k: val for k, val in s.items() if k != 'snapshot_hash'})
                windows = {}
                for row, unit in zip(rows, material['units']):
                    source = dict(source_ref=unit['unit_id'], unit_id=unit['unit_id'],
                        record_document_id='synthetic-structure:one', start=0, end=len(unit['full_text']),
                        locator=deepcopy(unit['source']['locator']), citation_eligible=True)
                    windows[unit['unit_id']] = dict(source=source, text=unit['full_text'])
                def dispatch(name, args):
                    self.assertEqual(name, 'read_skill_kb_section')
                    window = windows[args['unit_id']]
                    return SimpleNamespace(payload=dict(ok=True, complete=True,
                        items=[dict(source=deepcopy(window['source']), text=window['text'])]))
                reader = SimpleNamespace(source_enumeration=enumeration, conn=None,
                    registry=SimpleNamespace(delivery_windows=windows), dispatch=dispatch, returned=lambda *a: None)
                with patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([], [])):
                    prepared = inputs.prepare(SimpleNamespace(item_input=reader), f, s, lambda: None)
                request = inputs.request(f, s, prepared, [[rows[0]['row_id'], 'c1']])
                delivered = list(publics(json.loads(request['messages'][1]['content'])))
                actual = [m['source_fields']['fields'][field]['value'] for m, _ in delivered if 'source_fields' in m]
                self.assertEqual(actual, values)
                for row in rows:
                    ms = [m for m in prepared['materials'] if m['kind'] == 'source_row' and row['row_id'] in m['object_ids']]
                    self.assertTrue(ms)
                    self.assertTrue(all(m['source_fields'] == row['source_fields'] for m in ms))
                self.assertEqual(material['payload'].raw, untouched)
                self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_missing_null_empty_unknown_and_conflicting_containers_keep_originals(self):
        typ, field = 'CHARGE', 'new_original_field'
        pr = projection(typ, field)
        values = ['__MISSING__', None, '', 'UNSEEN', False, 0, {'raw': ['x', None]}]
        material, directory = original_rows(typ, values, field, 'envelope')
        spec = dict(selections=[dict(data_types=[typ], name_field='name', source_locator=samples.LOC)])
        rows = sources.enumerate_source_rows(material, directory, spec, source_field_projection=pr)['all_rows']
        for row, value in zip(rows, values):
            entry = row['source_fields']['fields'][field]
            self.assertIs(entry['present'], value != '__MISSING__')
            if value == '__MISSING__':
                self.assertNotIn('value', entry)
            else:
                self.assertEqual(type(entry['value']), type(value))
                self.assertEqual(entry['value'], value)
        # data_json's conflicting name cannot replace the declared envelope.
        material, directory = original_rows('MEDICATION', ['LONGTERM_ORDER'], 'data_source', 'envelope')
        material['payload'].data[0]['data_json']['data_source'] = 'CONFLICTING_JSON'
        material['payload'].raw['data'][0]['data_json']['data_source'] = 'CONFLICTING_JSON'
        spec['selections'][0]['data_types'] = ['MEDICATION']
        row = sources.enumerate_source_rows(material, directory, spec,
            source_field_projection=projection('MEDICATION'))['all_rows'][0]
        self.assertFalse(row['verified'])
        self.assertEqual(row['raw_fields']['data_source'], 'CONFLICTING_JSON')
        self.assertEqual(row['source_fields']['fields']['data_source']['value'], 'LONGTERM_ORDER')

    def test_freeze_only_declared_types_and_replay_never_reads_live_description(self):
        pr = sources.source_field_projection({'TREATMENT', 'UNDECLARED'})
        self.assertEqual(set(pr['bindings']), {'TREATMENT'})
        self.assertEqual(pr['bindings']['TREATMENT']['data_source'], dict(container='envelope', field='data_source'))
        self.assertIsNone(sources.source_field_projection({'UNDECLARED'}))
        f, s, p, _ = wire()
        request = inputs.request(f, s, p, [['o1', 'c1']])
        with patch.object(sources, 'source_field_projection', side_effect=AssertionError('live asset replay')):
            rebuilt = inputs.request(json.loads(dumps(f)), json.loads(dumps(s)), json.loads(dumps(p)), [['o1', 'c1']])
            self.assertEqual(request, rebuilt)
            self.assertEqual(inputs.validate_manifest(json.loads(dumps(request['manifest']))), request['messages'])
        f.pop('source_field_projection')
        s['packet_v2'] = bound_content(f)
        for obj in s['objects']:
            for member in obj['members']:
                member.pop('source_fields')
        for mat in p['materials']:
            mat.pop('source_fields', None)
            mat.pop('source_row_identity', None)
        p.pop('source_field_rows')
        old = inputs.request(f, s, p, [['o1', 'c1']])
        self.assertNotIn('source_field_projection', old['manifest'])
        self.assertNotIn('source_fields', dumps(old))

    def test_ordinary_encoded_and_template_compressed_manifests_round_trip_and_reject_public_tampering(self):
        for projected, encoded, templates in [(False, False, False), (False, True, False),
                (False, True, True), (True, False, False), (True, True, True)]:
            with self.subTest(projected=projected, encoded=encoded, templates=templates):
                f, s, p, _ = wire(modern=encoded or projected, projected=projected)
                request = inputs.request(f, s, p, [['o1', 'c1']])
                manifest = deepcopy(request['manifest'])
                body = json.loads(request['messages'][1]['content'])
                if encoded:
                    body['background_do_not_answer'] = encode(body['background_do_not_answer'], templates=templates)
                    manifest['background_encoding'] = body['background_do_not_answer']['schema_version']
                    manifest['schema_version'] = 'sent_manifest/v3' if projected else 'sent_manifest/v2'
                    refresh(manifest, body)
                inputs.validate_manifest(json.loads(dumps(manifest)))
                for target in ('target_row', 'background_row'):
                    changed = deepcopy(manifest)
                    body = json.loads(json.loads(changed['serialized_messages'])[1]['content'])
                    if isinstance(body['background_do_not_answer'], dict):
                        # Preserve the codec form; alter its shared/attribute metadata.
                        candidate = body['background_do_not_answer']
                        if target == 'background_row':
                            metadata_fields = candidate['common'].get('source_fields')
                            if metadata_fields is None:
                                metadata_fields = candidate['groups'][0]['attributes']['source_fields']
                            metadata_fields['fields']['data_source']['value'] = 'FORGED'
                        else:
                            body['target_materials'][0]['source_fields']['fields']['data_source']['value'] = 'FORGED'
                    else:
                        item = next(m for m, _ in publics(body) if m['kind'] == target)
                        item['source_fields']['fields']['data_source']['value'] = 'FORGED'
                    refresh(changed, body)
                    with self.assertRaises(ItemIdentityError):
                        inputs.validate_manifest(changed)

    def test_declared_container_member_and_locator_must_agree(self):
        for mutation in ('binding', 'member', 'locator', 'missing', 'double_missing', 'identity_missing', 'unknown_container'):
            with self.subTest(mutation=mutation):
                f, s, p, _ = wire()
                mat = p['materials'][0]
                if mutation == 'binding':
                    f['source_field_projection']['bindings']['SYNTHETIC']['data_source']['field'] = 'other'
                    s['packet_v2'] = bound_content(f)
                elif mutation == 'member':
                    s['objects'][0]['members'][0]['source_fields']['fields']['data_source']['value'] = 'other'
                elif mutation == 'locator':
                    mat['source']['locator']['detail_id'] = 'foreign'
                elif mutation == 'missing':
                    mat.pop('source_fields')
                elif mutation == 'double_missing':
                    mat = p['materials'][1]
                    mat.pop('source_fields')
                    p['source_field_rows'].pop('o2')
                    s['objects'] = s['objects'][:1]  # candidate background is not a target member
                elif mutation == 'identity_missing':
                    mat.pop('source_row_identity')
                else:
                    f['source_field_projection']['bindings']['SYNTHETIC']['data_source']['container'] = 'inferred'
                    s['packet_v2'] = bound_content(f)
                with self.assertRaises(ItemIdentityError):
                    inputs.request(f, s, p, [['o1', 'c1']])

    def test_category_projection_coexists_with_source_fields_without_changing_classification(self):
        from tests.unit.test_packet_classification_pg import ClassificationPageWireTests
        f, s, p, pairs = ClassificationPageWireTests().wire()
        baseline = inputs.request(f, s, p, pairs)
        f['source_field_projection'] = projection()
        rows = {r['row_id']: r for obj in s['objects'] for r in obj['members']}
        p['source_field_rows'] = {}
        for mat in p['materials']:
            if mat['kind'] != 'source_row':
                continue
            rid = mat['object_ids'][0]
            row = rows.get(rid)
            if row is None:
                row = dict(row_id=rid, data_type='SYNTHETIC', detail_id='detail-' + rid)
            row['source_fields'] = metadata(row, 'SYNTHETIC_SOURCE')
            p['source_field_rows'][rid] = deepcopy(row['source_fields'])
            mat['source_fields'] = deepcopy(row['source_fields'])
            mat['source_row_identity'] = {k:row[k] for k in ('data_type', 'detail_id')}
            mat['source']['locator'] = dict(detail_id=row['detail_id'])
        s['packet_v2'] = bound_content(f)
        s['snapshot_hash'] = digest({k: v for k, v in s.items() if k != 'snapshot_hash'})
        original_result = deepcopy(p['classification_result'])
        request = inputs.request(f, s, p, pairs)
        before, after = [json.loads(r['messages'][1]['content']) for r in (baseline, request)]
        self.assertEqual(before['declared_class_members'], after['declared_class_members'])
        self.assertEqual(p['classification_result'], original_result)
        self.assertTrue(any(m.get('classification_annotations') and m.get('source_fields') for m, _ in publics(after)))
        inputs.validate_manifest(json.loads(dumps(request['manifest'])))

    def test_partial_row_stays_blocked_without_blocking_an_unrelated_complete_row(self):
        f, s, p, rows = wire()
        f['fact_preparation']['source_sets'] = []
        f['fact_preparation']['scope_annotation'] = None
        windows = {}
        for row, material in zip(rows, p['materials']):
            row['sources'][0]['char_end'] = len(material['text'])
            windows[material['source']['unit_id']] = dict(source=deepcopy(material['source']), text=material['text'])
        for obj, row in zip(s['objects'], rows):
            obj['members'] = [deepcopy(row)]
        s['packet_v2'] = bound_content(f)
        s['snapshot_hash'] = digest({k: v for k, v in s.items() if k != 'snapshot_hash'})
        def dispatch(name, args):
            window = windows[args['unit_id']]
            source = deepcopy(window['source'])
            if args['unit_id'] == 'u1':
                source['end'] = 2
            return SimpleNamespace(payload=dict(ok=True, complete=True,
                items=[dict(source=source, text=window['text'][:source['end']])]))
        reader = SimpleNamespace(source_enumeration=dict(all_rows=rows, complete=True), conn=None,
            registry=SimpleNamespace(delivery_windows={w['source']['source_ref']: w for w in windows.values()}),
            dispatch=dispatch, returned=lambda *a: None)
        with patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([], [])):
            prepared = inputs.prepare(SimpleNamespace(item_input=reader), f, s, lambda: None)
        self.assertIn('o1', prepared['source_field_rows'])
        self.assertEqual(prepared['coverage']['originals']['missing_source_rows'], ['o1'])
        result = inputs.pages(f, s, prepared, input_cap=f['capacity_contract']['input_budget'])
        self.assertEqual({oid for page in result['pages'] for oid, _ in page['target_pairs']}, {'o2'})
        self.assertEqual({item['object_id'] for item in result['blocked_pairs']}, {'o1'})

    def test_json_false_cannot_be_changed_to_zero_under_recomputed_transport_hashes(self):
        for projected in (False, True):
            f, s, p, _ = wire(modern=projected, projected=projected)
            value = s['objects'][0]['members'][0]['source_fields']
            value['fields']['data_source']['value'] = False
            p['source_field_rows']['o1'] = deepcopy(value)
            p['materials'][0]['source_fields'] = deepcopy(value)
            request = inputs.request(f, s, p, [['o1', 'c1']])
            body = json.loads(request['messages'][1]['content'])
            body['target_materials'][0]['source_fields']['fields']['data_source']['value'] = 0
            manifest = deepcopy(request['manifest'])
            refresh(manifest, body)
            with self.assertRaises(ItemIdentityError):
                inputs.validate_manifest(manifest)

    def test_saved_failed_and_cancelled_readback_uses_frozen_fields_and_existing_seals(self):
        from tests.unit import test_packet_v2_terminal_readback as terminal
        base_frozen, base_row, base_preparation = terminal.frozen, terminal.row, terminal.preparation
        def frozen(*args, **kwargs):
            f = base_frozen(*args, **kwargs)
            f['source_field_projection'] = projection()
            return f
        def row(*args, **kwargs):
            result = base_row(*args, **kwargs)
            result['source_fields'] = metadata(result, 'FROZEN_SOURCE')
            return result
        def preparation(rows):
            p = base_preparation(rows)
            p['source_field_rows'] = {r['row_id']: deepcopy(r['source_fields']) for r in rows}
            for r, m in zip(rows, p['materials']):
                m['source_fields'] = deepcopy(r['source_fields'])
                m['source_row_identity'] = {k:r[k] for k in ('data_type', 'detail_id')}
                m['source']['locator'] = dict(detail_id=r['detail_id'])
            return p
        with patch.object(terminal, 'frozen', side_effect=frozen), patch.object(terminal, 'row', side_effect=row), \
                patch.object(terminal, 'preparation', side_effect=preparation):
            case = terminal.TerminalReadbackTests()
            try:
                case.setUp()
                with patch.object(sources, 'source_field_projection', side_effect=AssertionError('live asset readback')):
                    for status in ('failed', 'cancelled'):
                        case.parent['status'] = status
                        projected = case.project()
                        report = json.loads(projected['output_object_json'])
                        self.assertEqual(report['completion']['model_pairs'], 10)
                        self.assertEqual(sources.bound_source_rows.call_args.kwargs['source_field_projection'],
                            case.f['source_field_projection'])
                options = json.loads(case.parent['options_json'])
                options['_packet_v2_preparation']['preparation']['materials'][0]['source_fields']['fields']['data_source']['value'] = 'FORGED'
                case.parent['options_json'] = dumps(options)
                self.assertFalse(case.project().get('output_object_json'))
            finally:
                case.doCleanups()


if __name__ == '__main__':
    unittest.main()
