"""Synthetic PDF rows through packet preparation; no database/model fixtures."""
from copy import deepcopy
from functools import partial
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.support import packet_v2 as samples
from app.services import packet_fact_preparation as facts
from app.services import packet_source_fields as source_fields
from app.services import packet_v2_input as inputs
from app.services import patient_record_pdf_source_rows as pdf_rows
from app.services.check_items_contract import ItemIdentityError, digest, freeze, validate_snapshot
from app.services.packet_v2_contract import bound_content
from app.services.packet_v2_required_sources import row_locations
from app.services.patient_record_search import physical_text


PDF = 'PDF_TABLE_ROW'
DOCUMENT = '合成记录表'


def mapping():
    return dict(version='synthetic/1', document_types=[DOCUMENT], field_bindings=dict(
        name=[['项目']], quantity=[['数量']]))


def value_set():
    return dict(values=['目标项'], known_values=['目标项', '其他项'],
        aliases={'目标别名': '目标项'}, confirmed=True, source_locator=samples.LOC)


def declaration():
    return dict(selections=[dict(data_types=[PDF], name_field='name', exact_names=value_set(),
        source_locator=samples.LOC)], pdf_tables=[mapping()])


def table_material(html, *, uid='pdf-table'):
    unit = dict(unit_id=uid, page_no=3, order_index=0, unit_type='table',
        full_text='not the selected table representation',
        table_ref=dict(raw_structure=dict(html=html)), structure_defect=False,
        recognition='ocr', table_recognition='ocr', content={}, source=dict(method='ocr'))
    material = dict(version_id='record-v', parse_run_id='parse-p', file_sha256='file-hash',
        structure_id='structure-s', structure_sha256='structure-hash', source_kind='pdf',
        status='active', original_verified=True, directory_complete=True,
        pages=[dict(page_no=3, status='success', artifact_sha256='page-hash', selected_source='ocr')],
        documents=[dict(document_id='pdf-doc', document_type=DOCUMENT, start_page=3, end_page=3,
            unit_ids=[uid])], units=[unit])
    return material


def enumeration(names=('目标项',)):
    html = '<table><tr><th>项目</th><th>数量</th></tr>' + ''.join(
        f'<tr><td>{name}</td><td>{n}</td></tr>' for n, name in enumerate(names, 1)) + '</table>'
    material = table_material(html)
    return pdf_rows.enumerate_declared_source_rows(material, declaration()), material


def preparation_spec():
    return dict(schema_version='fact_preparation/v1', value_sets={'names': value_set()},
        source_sets=[dict(id='pdf_background', record_source='source_rows', data_types=[PDF],
            name_field='name', exact_names_ref='names', unresolved_policy='retain_as_unknown',
            member_identity_fields=['detail_id'], association_fields=['name'], source_locator=samples.LOC)],
        columns=[], calculations=[], parameters={})


def pdf_version():
    version = samples.version(2)
    version['output_schema']['result_contract']['source_rows'] = declaration()
    checks = version['output_schema']['result_contract']['checks']
    checks[0]['input_scope']['fields'] = [dict(field_key='name', scope='object')]
    checks[1]['input_scope']['fields'] = [dict(field_key='execution_date', scope='object')]
    version['skill_config']['material_plan']['fact_preparation'] = preparation_spec()
    return version


def frozen_snapshot(result, version=None):
    version = version or pdf_version()
    # Supply the declared field catalog just as freeze_packet_run_options does;
    # the generic fixture otherwise passes no object fields to the validator.
    from app.services.per_check_packet_contract import freeze_packet_version
    fields = sorted({s['field_key'] for c in version['output_schema']['result_contract']['checks']
        for s in c['input_scope'].get('fields', [])})
    with patch.object(samples, 'freeze_packet_version', partial(freeze_packet_version,
            field_catalog=dict(object=fields, related_objects=fields, context=['record', *fields]))):
        frozen = samples.frozen(version, compact_coverage=True)
    snapshot = freeze(version['output_schema']['result_contract'], result['objects'], complete=result['complete'],
        generation=result['identity'], context=dict(general_run_id=frozen['run_id'],
            encounter_id='synthetic-encounter', version_id='record-v'), version_id=frozen['skill_version_id'])
    snapshot['source_enumeration'] = {k: deepcopy(result[k]) for k in ('complete', 'counts', 'decisions')}
    snapshot['packet_v2'] = bound_content(frozen)
    snapshot['snapshot_hash'] = digest({k: v for k, v in snapshot.items() if k != 'snapshot_hash'})
    return frozen, snapshot


class BoundTableReader:
    """Only selected in-memory representations; delivery windows match reads."""
    def __init__(self, text, *, representation='table_text'):
        self.text = text
        self.representation = representation
        self.registry = SimpleNamespace(delivery_windows={})
        self.calls = []
        self.conn = None
        self.context = {}
        self.source_rows = True

    def dispatch(self, tool, args):
        if tool != 'read_skill_kb_section' or 'continuation' in args:
            raise AssertionError('unexpected tool or continuation')
        self.calls.append(deepcopy(args))
        rep = self.representation if self.representation is not None else args['representation']
        text = self.text[rep] if isinstance(self.text, dict) else self.text
        source = dict(source_ref='read-'+str(len(self.calls)), unit_id=args['unit_id'], page_no=3,
            record_document_id='pdf-doc', representation=rep, source_kind='pdf', start=0,
            end=len(text), citation_eligible=True)
        self.registry.delivery_windows[source['source_ref']] = dict(source=deepcopy(source))
        return SimpleNamespace(payload=dict(ok=True, complete=True, items=[dict(text=text, source=source)]))

    def returned(self, *_args):
        pass


class PdfPacketIntegrationTests(unittest.TestCase):
    def test_pdf_schema_requires_mapping_and_open_vocabulary_on_targets_and_background(self):
        facts.SourceRows.model_validate(declaration())
        facts.FactPreparation.model_validate(preparation_spec())
        absent = declaration()
        absent.pop('pdf_tables')
        with self.assertRaisesRegex(ValueError, 'pdf_table_mapping_required'):
            facts.SourceRows.model_validate(absent)
        for target in (True, False):
            spec = declaration() if target else preparation_spec()
            values = spec['selections'][0]['exact_names'] if target else spec['value_sets']['names']
            values.pop('known_values')
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'pdf_open_vocabulary_required'):
                (facts.SourceRows if target else facts.FactPreparation).model_validate(spec)
        historical = dict(selections=[dict(data_types=['MEDICATION'], source_locator=samples.LOC)])
        facts.SourceRows.model_validate(historical)

    def test_target_and_background_selection_keep_unknown_and_exclude_only_known_nonmembers(self):
        result, _ = enumeration(('目标项', '其他项', '词域外名称', '', '目标别名'))
        rows = result['all_rows']
        by_name = {row['raw_fields'].get('name'): row for row in rows}
        statuses = {obj['raw_fields'].get('name'): obj['source_status'] for obj in result['objects'].values()}
        self.assertEqual(statuses, {'目标项': 'included', '词域外名称': 'unknown', None: 'unknown', '目标别名': 'included'})
        self.assertNotIn(by_name['其他项']['row_id'], result['objects'])
        self.assertEqual(result['available_data_types'], [PDF])
        prepared = facts.prepare_sets(rows, facts.FactPreparation.model_validate(preparation_spec()).model_dump(),
            complete=True, available_data_types=result['available_data_types'])['pdf_background']
        members = {member['raw_fields'].get('name'): member for member in prepared['members']}
        self.assertEqual(set(members), {'目标项', '词域外名称', None, '目标别名'})
        self.assertEqual(members['词域外名称']['selected'], 'unknown')
        self.assertEqual(members[None]['unknown_fields'], ['name'])
        self.assertEqual(members['目标别名']['fields']['name'], '目标项')
        self.assertEqual([r['row_id'] for r in prepared['excluded']], [by_name['其他项']['row_id']])
        self.assertTrue(prepared['complete'])

    def test_row_locations_include_multilevel_headers_and_rowspan_owner_not_filldown(self):
        html = ('<table><tr><th rowspan="2">项目</th><th colspan="2">开立</th></tr>'
            '<tr><th>日期</th><th>数量</th></tr>'
            '<tr><td rowspan="2">目标项😀</td><td>2026-01-01</td><td>1</td></tr>'
            '<tr><td>2026-01-02</td><td>2</td></tr>'
            '<tr><td></td><td>2026-01-03</td><td>3</td></tr></table>')
        material = table_material(html)
        spec = declaration()
        spec['pdf_tables'][0]['field_bindings'] = dict(name=[['项目']], date=[['开立', '日期']], quantity=[['开立', '数量']])
        spec['selections'][0].pop('exact_names')
        result = pdf_rows.enumerate_declared_source_rows(material, spec)
        first, second, blank = result['all_rows']
        self.assertEqual(second['field_sources']['name'][0]['row_no'], first['sources'][0]['row_no'])
        self.assertNotIn('name', blank['raw_fields'])
        self.assertEqual(blank['verification']['unresolved_fields']['name'], 'empty_cell')
        text = physical_text(material['units'][0], 'table_text')
        locations = row_locations(second)
        self.assertEqual(len(locations), len({digest(location) for location in locations}))
        self.assertEqual({location['row_no'] for location in locations}, {0, 1, 2, 3})
        excerpts = [text[location['char_start']:location['char_end']] for location in locations]
        for expected in ('目标项😀', '项目', '开立', '日期', '数量'):
            self.assertIn(expected, excerpts)
        reader = BoundTableReader(text)
        materials, gaps = inputs.read_source_rows(reader, [second], lambda: None)
        self.assertEqual(gaps, [])
        self.assertEqual(len(reader.calls), 1)
        self.assertTrue(all(m['text'] == text[m['source']['start']:m['source']['end']] for m in materials))
        self.assertEqual({m['source']['row_no'] for m in materials}, {0, 1, 2, 3})

    def test_cached_reads_reject_wrong_page_document_and_explicit_representation(self):
        source = dict(unit_id='pdf-table', page_no=3, record_document_id='pdf-doc',
            representation='table_text', row_no=0, char_start=0, char_end=3)
        first = dict(row_id='a', data_type=PDF, detail_id='pdf:a', sources=[source])
        for key, bad in [('page_no', 4), ('record_document_id', 'another-document')]:
            reader = BoundTableReader('合成行')
            second = deepcopy(first)
            second['row_id'] = 'b'
            second['sources'][0][key] = bad
            with self.subTest(key=key), self.assertRaisesRegex(ItemIdentityError, 'packet_source_unit_mismatch'):
                inputs.read_source_rows(reader, [first, second], lambda: None)
            self.assertEqual(len(reader.calls), 1, 'the second row must exercise a cache hit')
        first = deepcopy(first)
        first['data_type'] = 'SYNTHETIC'
        first['sources'][0].pop('representation')
        second = deepcopy(first)
        second['row_id'] = 'b'
        second['sources'][0]['representation'] = 'full_text'
        reader = BoundTableReader('合成行', representation='table_text')
        with self.assertRaisesRegex(ItemIdentityError, 'packet_source_unit_mismatch'):
            inputs.read_source_rows(reader, [first, second], lambda: None)
        self.assertEqual(len(reader.calls), 1)

    def test_same_unit_different_representations_are_read_separately(self):
        rows = [dict(row_id=rep, data_type='SYNTHETIC', sources=[dict(unit_id='pdf-table', page_no=3,
            representation=rep, char_start=0, char_end=3)]) for rep in ('table_text', 'full_text')]
        reader = BoundTableReader({'table_text': '表格行', 'full_text': '全文行'}, representation=None)
        materials, gaps = inputs.read_source_rows(reader, rows, lambda: None)
        self.assertEqual(gaps, [])
        self.assertEqual([m['text'] for m in materials], ['表格行', '全文行'])
        self.assertEqual([call['representation'] for call in reader.calls], ['table_text', 'full_text'])

    def test_mixed_pdf_and_his_projection_needs_no_pdf_detail_locator_and_rejects_his_attacks(self):
        result, material = enumeration()
        pdf = result['all_rows'][0]
        his = samples.row(99)
        projection = dict(schema_version='source-fields/v1', description_sha256='a'*64,
            bindings={'SYNTHETIC': {'data_source': dict(container='envelope', field='data_source')}})
        his['source_fields'] = source_fields.project_row(dict(id=his['detail_id'], data_type='SYNTHETIC',
            data_json={'data_source': 'SHADOW'}), dict(id=his['detail_id'], data_source='ORIGINAL'), projection)
        reader = BoundTableReader(physical_text(material['units'][0], 'table_text'))
        pdf_materials, gaps = inputs.read_source_rows(reader, [pdf], lambda: None, source_projection=projection)
        self.assertFalse(gaps)
        his_material = dict(kind='source_row', text='合成院内原文', object_ids=[his['row_id']], check_ids=[],
            source=dict(locator={'detail_id': his['detail_id']}), source_fields=deepcopy(his['source_fields']),
            source_row_identity={k: his[k] for k in ('data_type', 'detail_id')})
        snapshot = dict(objects=[dict(members=[pdf, his])])
        rows = {his['row_id']: deepcopy(his['source_fields'])}
        source_fields.validate_materials(projection, pdf_materials+[his_material], snapshot, rows)
        self.assertTrue(all('locator' not in m['source'] and 'source_fields' not in m for m in pdf_materials))
        self.assertEqual(his['source_fields']['fields']['data_source']['value'], 'ORIGINAL')
        for attack in ('container', 'locator', 'value'):
            attacked = deepcopy(his_material)
            if attack == 'container':
                attacked['source_fields']['fields']['data_source']['container'] = 'data_json'
            elif attack == 'locator':
                attacked['source']['locator']['detail_id'] = 'foreign-detail'
            else:
                attacked['source_fields']['fields']['data_source']['value'] = 'SHADOW'
            with self.subTest(attack=attack), self.assertRaises(ItemIdentityError):
                source_fields.validate_materials(projection, pdf_materials+[attacked], snapshot, rows)

    def test_frozen_pdf_field_state_and_request_unknowns_are_check_specific(self):
        result, material = enumeration(('词域外名称',))
        frozen, snapshot = frozen_snapshot(result)
        member = snapshot['objects'][0]['members'][0]
        self.assertEqual(snapshot['objects'][0]['source_status'], 'unknown')
        self.assertIn('quantity', snapshot['objects'][0]['field_sources'])
        original = deepcopy(member)
        result['all_rows'][0]['raw_fields']['name'] = 'mutated after freeze'
        self.assertEqual(snapshot['objects'][0]['members'][0], original)
        validate_snapshot(snapshot)
        reader = BoundTableReader(physical_text(material['units'][0], 'table_text'))
        source_materials, gaps = inputs.read_source_rows(reader, [member], lambda: None)
        self.assertEqual(gaps, [])
        prepared = dict(materials=source_materials, scope={}, coverage=dict(preparation_complete=True, gaps=[]))
        oid = snapshot['object_ids'][0]
        request = inputs.request(frozen, snapshot, prepared, [[oid, 'c1'], [oid, 'c2']])
        body = json.loads(request['messages'][1]['content'])
        target = body['targets'][0]
        self.assertEqual(target['source_input']['selection_status'], 'unknown')
        self.assertEqual(target['source_input']['source_kind'], 'pdf')
        self.assertEqual(target['source_input']['fields'][0]['field_roles']['quantity']['header_path'], ['数量'])
        checks = {check['check_id']: check for check in target['checks']}
        self.assertEqual(checks['c1']['unresolved_source_fields'], [])
        self.assertEqual(checks['c2']['unresolved_source_fields'], ['execution_date'])
        self.assertIn('source_input仅说明PDF原行', request['messages'][0]['content'])
        self.assertEqual(inputs.validate_manifest(request['manifest']), request['messages'])

    def test_pdf_missing_his_categories_are_unavailable_not_complete_zero_and_do_not_block_plain_checks(self):
        result, material = enumeration()
        version = pdf_version()
        spec = version['skill_config']['material_plan']['fact_preparation']
        for kind in ('V_MEDICATION', 'CASE_INFO'):
            spec['source_sets'].append(dict(id=kind, record_source='source_rows', data_types=[kind],
                unresolved_policy='retain_as_unknown', member_identity_fields=['detail_id'],
                association_fields=['name'], source_locator=samples.LOC))
        spec['calculations'] = [dict(id='execution_count', operation='count', source_set_ref='V_MEDICATION',
            operands=[], check_ids=['c2'], time_role='source_date', source_locator=samples.LOC)]
        frozen, snapshot = frozen_snapshot(result, version)
        reader = BoundTableReader(physical_text(material['units'][0], 'table_text'))
        reader.source_enumeration = result
        host = SimpleNamespace(item_input=reader)
        prepared = inputs.prepare(host, frozen, snapshot, lambda: None)
        legacy = {k: v for k, v in frozen.items() if k != 'coverage_projection'}
        legacy_prepared = inputs.prepare(host, legacy, snapshot, lambda: None)
        self.assertEqual(prepared['pair_input_gaps'], [])
        self.assertTrue(prepared['coverage']['preparation_complete'])
        for kind in ('V_MEDICATION', 'CASE_INFO'):
            coverage = prepared['coverage']['source_sets'][kind]
            self.assertFalse(coverage['enumeration_complete'])
            self.assertEqual(coverage['unavailable_data_types'], [kind])
            self.assertEqual(coverage['members'], [])
            self.assertNotIn('excluded', coverage)
            excluded = legacy_prepared['coverage']['source_sets'][kind]['excluded']
            self.assertEqual(coverage['excluded_summary'], dict(count=1, ordered_sha256=digest(excluded),
                reason_counts=dict(source_type_not_selected=1)))
        oid = snapshot['object_ids'][0]
        calculation = prepared['calculations'][oid]['execution_count']
        self.assertEqual(calculation['status'], 'unknown')
        self.assertIsNone(calculation['result'])
        self.assertIn('aggregate_coverage_unknown', calculation['unknown_reasons'])
        pairs = [[oid, 'c1'], [oid, 'c2']]
        request = inputs.request(frozen, snapshot, prepared, pairs)
        self.assertEqual(request['messages'], inputs.request(legacy, snapshot, legacy_prepared, pairs)['messages'])
        body = json.loads(request['messages'][1]['content'])
        for kind in ('V_MEDICATION', 'CASE_INFO'):
            public = body['preparation_coverage']['source_sets'][kind]
            self.assertFalse(public['enumeration_complete'])
            self.assertEqual(public['unavailable_data_types'], [kind])
        self.assertEqual(len(body['targets'][0]['checks']), 2)
        self.assertEqual(body['targets'][0]['checks'][0]['unresolved_source_fields'], [])


if __name__ == '__main__':
    unittest.main()
