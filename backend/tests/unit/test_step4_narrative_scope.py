"""Authoring column scope and original PDF delivery with synthetic records only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.schemas.authoring_form import BridgeConfirmation
from app.schemas.general_authoring import SkillDraftSpec
from app.services import authoring_runtime_bridge as bridge
from app.services import packet_v2_contract
from app.services import packet_v2_input
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_snapshots as snapshots
from app.services.authoring_form_service import AuthoringFormError
from app.services.general_authoring_service import _draft_skill_config
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.patient_record_structure import rule_type
from app.services.per_check_packet_contract import validate_packet_declaration
from app.services.skill_brief import digest
from app.services.tool_runtime import bound_record_reader as reader
from app.services.tool_runtime import read_skill_kb_section_tool as generic
from tests.support import packet_v2 as packet_fixture
from tests.support.authoring_bridge import capabilities
from tests.unit.test_authoring_runtime_bridge import aspect_columns, checkpoint


PDF_ONLY = {'手术记录', '麻醉记录', '麻醉小结'}


class Step4NarrativeScopeTests(unittest.TestCase):
    def setUp(self):
        self.checkpoint = checkpoint('medication')
        self.caps = snapshots.authoring_bridge_sources(None, user_id=None, is_admin=False)
        self.caps['packet_runtime'] = capabilities()['packet_runtime']
        self.pdf = next(s['id'] for s in self.caps['sources'] if s.get('source_kind') == 'pdf')
        self.his = next(s['id'] for s in self.caps['sources'] if not s.get('source_kind') and s.get('target_supported'))

    def confirmation(self, source_id):
        value = bridge.propose(self.checkpoint, self.caps, source_id=source_id)['confirmation']
        value['columns'] = value['columns'] or aspect_columns(self.checkpoint)
        value.update(background_source_ids=[], label_categories=dict(ok='no_concern', issue='issue',
            manual='manual_required'), object_unit='source_row')
        value['target']['mode'] = 'all'
        return value

    def compile(self, value, caps=None):
        return bridge.compile_bridge(self.checkpoint, value, caps or self.caps, name='合成栏目')

    @staticmethod
    def columns(compiled):
        return compiled['candidate']['skill_spec']['material_plan']['fact_preparation']['columns']

    def test_pdf_scope_is_separate_from_the_verified_his_directory(self):
        proposal = bridge.propose(self.checkpoint, self.caps, source_id=self.pdf)
        scope = proposal['narrative_scope']
        self.assertEqual(scope['document_types'], ['入院记录', '出院记录', '日常病程记录', '病案首页', '超声报告'])
        self.assertEqual(set(scope['pdf_document_types']), (set(scope['document_types']) - {'超声报告'}) | PDF_ONLY)
        self.assertTrue(PDF_ONLY.isdisjoint(snapshots.SOURCE_TYPES.values()))
        self.assertEqual(next(s for s in proposal['sources'] if s['id'] == self.pdf)['source_kind'], 'pdf')
        self.assertNotIn('source_kind', next(s for s in proposal['sources'] if s['id'] == self.his))

    def test_legacy_confirmation_and_generated_candidate_round_trip_without_new_bytes(self):
        previous_caps = deepcopy(self.caps)
        previous_caps['narrative_scope'].pop('pdf_document_types', None)
        value = self.confirmation(self.pdf)
        for column in value['columns']:
            self.assertNotIn('document_types', column)
        self.assertEqual(BridgeConfirmation.model_validate(value).model_dump(mode='json'), value)
        self.assertEqual(value['capabilities_hash'], digest(previous_caps))
        previous = self.compile(value, previous_caps)
        self.assertEqual(self.compile(value), previous)
        self.assertEqual(self.columns(previous)[0]['selector']['record_source']['document_types'],
            previous_caps['narrative_scope']['document_types'])

    def test_explicit_selection_compiles_and_binds_only_its_column(self):
        value = self.confirmation(self.pdf)
        default = self.compile(value)
        value['columns'][0]['document_types'] = ['手术记录', '麻醉记录']
        compiled = self.compile(value)
        columns = self.columns(compiled)
        self.assertEqual(columns[0]['selector']['record_source'],
            dict(mode='all_hits', document_types=['手术记录', '麻醉记录'], keywords=[]))
        self.assertEqual(columns[1], self.columns(default)[1])
        self.assertEqual(compiled['confirmation']['columns'][0]['document_types'], ['手术记录', '麻醉记录'])
        self.assertNotEqual(compiled['generation_key'], default['generation_key'])
        candidate = compiled['candidate']
        spec = SkillDraftSpec.model_validate(candidate['skill_spec'], context={'inherited_bundle':True}).model_dump()
        version = dict(runtime_mode=spec['runtime_mode'], execution_protocol=spec['execution_protocol'],
            input_schema=spec['input_schema'], output_schema=spec['output_schema'], logic_notes=spec['system_prompt'],
            bundle_files=spec['bundle_files'], skill_config=_draft_skill_config(dict(candidate, skill_spec=spec)), evidence_required=True)
        runtime = packet_v2_contract.validate(version, validate_packet_declaration(version))
        self.assertEqual(runtime['fact_preparation']['columns'][0]['selector'], columns[0]['selector'])
        his = self.confirmation(self.his)
        his['columns'][0]['document_types'] = ['入院记录']
        self.assertEqual(self.columns(self.compile(his))[0]['selector']['record_source']['document_types'], ['入院记录'])

    def test_stale_or_unavailable_explicit_types_are_rejected(self):
        for source, invalid in ((self.his, '手术记录'), (self.pdf, '超声报告'), (self.pdf, '不存在的文书')):
            with self.subTest(source=source, invalid=invalid):
                value = self.confirmation(source)
                value['columns'][0]['document_types'] = [invalid]
                with self.assertRaises(AuthoringFormError) as err:
                    bridge.validate_confirmation(self.checkpoint, value, self.caps)
                self.assertEqual(err.exception.code, 'bridge_column_document_types_unavailable')
                self.assertIn(invalid, err.exception.detail['message'])
        value = self.confirmation(self.pdf)
        value['columns'][0]['document_types'] = ['手术记录']
        revised_caps = deepcopy(self.caps)
        revised_caps['narrative_scope']['pdf_document_types'].remove('手术记录')
        self.assertEqual(value['capabilities_hash'], bridge.capabilities_hash(revised_caps))
        with self.assertRaises(AuthoringFormError) as err:
            self.compile(value, revised_caps)
        self.assertEqual(err.exception.code, 'bridge_column_document_types_unavailable')
        for invalid in ([], ['入院记录', '入院记录'], [' ']):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                value = self.confirmation(self.pdf)
                value['columns'][0]['document_types'] = invalid
                BridgeConfirmation.model_validate(value)

    def test_selected_pdf_sections_deliver_real_bound_originals_and_ranges(self):
        value = self.confirmation(self.pdf)
        value['columns'][0]['document_types'] = ['手术记录', '麻醉记录', '麻醉小结']
        column = deepcopy(self.columns(self.compile(value))[0])
        column['check_ids'] = ['c1']
        titles = ['手术记录', '麻醉记录单', '麻醉小结', '出院记录']
        pages, sections = {}, []
        for number, title in enumerate(titles, 1):
            units = [dict(unit_id=f'u{number}:{index}', page_no=number, order_index=index, unit_type='text',
                full_text=text, source={'method':'text_layer'}, quality={'page_grade':'native'})
                for index, text in enumerate((title, f'合成原文第{number}段。'))]
            pages[number] = dict(page=dict(status=next(iter(reader.processing.SUCCESS)), quality_grade='native'), units=units)
            sections.append(dict(document_id=f'doc:{number}', document_type=rule_type(units),
                start_page=number, end_page=number, unit_ids=[unit['unit_id'] for unit in units]))
        self.assertEqual([s['document_type'] for s in sections], ['手术记录', '麻醉记录', '麻醉小结', '出院记录'])
        context = dict(general_run_id='run', user_id='author', encounter_id='enc', version_id='version',
            parse_run_id='parse', document_id='upload', source_kind='pdf',
            directory=dict(document_structure={'status':'complete'}, items=sections))
        qa = dict(context, qa_run_id='qa')
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb')
        registry.windowed_delivery = True
        bound = reader.BoundRecordReader(None, SimpleNamespace(run_id='run', user_id='author', encounter_context=context), registry)
        tool = generic.build_read_skill_kb_section_tool(None, receipt_minter=lambda _:self.fail('unexpected KB receipt'),
            record_reader=bound).build_executor(SimpleNamespace(), SimpleNamespace())
        record = SimpleNamespace(conn=None, context=context, registry=registry,
            source_enumeration=dict(all_rows=[packet_fixture.row(1)], complete=True),
            dispatch=lambda _, args:tool(args), returned=lambda *_:None, source_rows=True)
        frozen = packet_fixture.frozen()
        frozen['fact_preparation']['columns'] = [column]
        with patch.object(reader.contexts, 'revalidate', return_value=(context, {}, {'parse_run_id':'parse'})), \
                patch.object(reader.contexts, 'new_qa_context', return_value=(qa, {}, {})), \
                patch.object(reader.processing, 'page_rows', return_value=[dict(page_no=i) for i in pages]), \
                patch.object(reader.access, 'page_content', side_effect=lambda _c,_v,_r,i,**_k:deepcopy(pages[i])) as page_read, \
                patch.object(evidence, 'execute'), \
                patch.object(packet_v2_input, 'read_source_rows', return_value=([], [])), \
                patch('app.services.per_check_packet_retrieval.prepare_v2_references', return_value=([], [])):
            prepared = packet_v2_input.prepare(SimpleNamespace(item_input=record), frozen,
                packet_fixture.snapshot([packet_fixture.row(1)]), lambda:None)
        self.assertNotIn(4, [call.args[3] for call in page_read.call_args_list])
        coverage = prepared['coverage']['columns'][0]
        self.assertIsNone(coverage['gap'])
        self.assertEqual(coverage['coverage'], dict(candidate_documents=3, read_documents=3,
            expected_units=6, read_units=6, matched_originals=6, complete=True))
        self.assertEqual({m['text'] for m in prepared['narrative_sources']},
            {u['full_text'] for n in (1, 2, 3) for u in pages[n]['units']})
        for material in prepared['narrative_sources']:
            source = material['source']
            self.assertEqual(source['record_document_id'], f"doc:{source['page_no']}")
            self.assertIn(f"/pages/{source['page_no']}.png", source['original_page_url'])
            self.assertEqual(material['column_ids'], [column['id']])
            self.assertTrue(evidence.valid_subset(registry.delivery_windows[source['source_ref']]['source'],
                dict(source, excerpt=material['text']), qa_run_id='qa', user_id='author', general_run_id='run'))
