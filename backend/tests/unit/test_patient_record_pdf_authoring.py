"""PDF author preview/compiler contracts; synthetic records and mocked I/O only."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import patch

from app.services import authoring_runtime_bridge as bridge
from app.services import authoring_target_scope as scope
from app.services import patient_record_pdf_source_rows as pdf
from app.services import patient_record_snapshots as snapshots
from app.services.authoring_form_service import AuthoringFormError
from app.services.packet_fact_preparation import SourceRows
from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation, FIX


def capabilities():
    caps = FIX['capabilities']()
    caps['sources'].append(dict(id='pdf_order_rows', label='上传病历中的医嘱表',
        unit_label='医嘱表原行', name_field='order_text', data_types=['PDF_TABLE_ROW'],
        source_kind='pdf', object_unit='source_row', row_unit='one_physical_table_row',
        pdf_tables=[dict(version='synthetic/1', document_types=['医嘱单（长期）'],
            field_bindings=dict(order_text=[['医嘱内容']]), header_labels=['时间'])]))
    return caps


def fixture(mode='all', *, target='pdf_order_rows', background=None):
    cp, caps = checkpoint('medication'), capabilities()
    c = confirmation(cp)
    c.update(capabilities_hash=bridge.capabilities_hash(caps), columns=[],
        background_source_ids=[target] if background is None else background)
    c['target'].update(source_id=target, mode=mode,
        exact_names=['合成甲40mg'] if mode == 'exact_names' else [],
        sample_version_ids=['00000000-0000-0000-0000-000000000002'])
    return cp, caps, c


def material():
    html = ('<table><tr><td>医嘱内容</td><td>时间</td></tr>'
            '<tr><td>合成甲40mg</td><td>10:00</td></tr>'
            '<tr><td>未知原格😀</td><td>11:00</td></tr>'
            '<tr><td>合成甲40mg</td><td>12:00</td></tr><tr><td></td><td></td></tr></table>')
    return dict(version_id='00000000-0000-0000-0000-000000000002', parse_run_id='p',
        file_sha256='f', structure_id='s', structure_sha256='h', source_kind='pdf',
        status='active', original_verified=True, directory_complete=True,
        pages=[dict(page_no=1, status='success', artifact_sha256='page', selected_source='ocr')],
        documents=[dict(document_id='s:d', document_type='医嘱单（长期）', start_page=1,
            end_page=1, unit_ids=['u'])], units=[dict(unit_id='u', page_no=1, order_index=0,
            unit_type='table', full_text='another representation',
            table_ref=dict(raw_structure=dict(html=html)), content={},
            recognition='ocr', table_recognition='ocr', source=dict(method='ocr'))])


@contextmanager
def readers(source_kind='pdf', sample=None):
    sample = material() if sample is None else sample
    version = dict(encounter_id='synthetic-encounter', version_id=sample['version_id'],
        source_kind=source_kind, parse_run_id='p', structure_id='s')
    with ExitStack() as stack:
        user = stack.enter_context(patch('app.services.patient_record_run_context.load_user', return_value={'user_id':'u'}))
        acl = stack.enter_context(patch('app.services.patient_record_access.version', return_value=version))
        authorize = stack.enter_context(patch('app.services.patient_record_run_context.authorized_version', return_value=(version, None)))
        load = stack.enter_context(patch.object(pdf, 'load_material', return_value=sample))
        enum = stack.enter_context(patch.object(pdf, 'enumerate_declared_source_rows', wraps=pdf.enumerate_declared_source_rows))
        his = stack.enter_context(patch('app.services.patient_record_runtime_source.snapshot_material'))
        stack.enter_context(patch('app.services.patient_record_report_presentation.record_identity', return_value={'label':'合成样例'}))
        yield dict(version=version, user=user, acl=acl, authorize=authorize, load=load, enum=enum, his=his)


class PdfAuthoringTests(unittest.TestCase):
    def test_literal_names_preview_and_runtime_use_identical_declaration_identity_and_decisions(self):
        cp, caps, c = fixture('exact_names')
        source = bridge.source_map(caps)['pdf_order_rows']
        compiled = bridge.compile_bridge(cp, c, caps, name='合成技能')
        declaration = compiled['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']
        self.assertEqual(SourceRows.model_validate(declaration).model_dump()['pdf_tables'], source['pdf_tables'])
        with readers() as io:
            result = bridge.read_sample(None, version_id=io['version']['version_id'], source=source,
                user_id='u', is_admin=False, selection=declaration['selections'][0])
            io['acl'].assert_called_once_with(None, io['version']['version_id'], {'user_id':'u'}, lock=True, shared_lock=True)
            io['authorize'].assert_called_once_with(None, 'synthetic-encounter', io['version']['version_id'], {'user_id':'u'}, lock=True)
            io['his'].assert_not_called()
            self.assertEqual(io['enum'].call_args.args[1], declaration)
            with patch('app.services.patient_record_run_context.revalidate', return_value=(None, io['version'], None)):
                actual, _ = snapshots.bound_source_rows(None,
                    dict(parse_run_id='p', structure_id='s'), declaration)
        self.assertEqual(result['identity'], actual['identity'])
        self.assertEqual(result['decisions'], actual['decisions'])
        self.assertEqual(len(result['objects']), 3)  # Two identical physical cells remain two members.
        self.assertEqual([o['source_status'] for o in result['objects'].values()], ['included', 'unknown', 'included'])
        self.assertEqual(declaration['selections'][0]['exact_names']['known_values'], ['合成甲40mg'])

    def test_names_interface_only_confirms_literal_verified_cells_and_retains_unrecognized(self):
        _, caps, _ = fixture()
        source = bridge.source_map(caps)['pdf_order_rows']
        with readers() as io:
            result = bridge.read_sample(None, version_id=io['version']['version_id'], source=source,
                user_id='u', is_admin=False, names=['合成甲40mg'])
            self.assertEqual(io['enum'].call_args.args[1]['selections'][0]['exact_names']['known_values'], ['合成甲40mg'])
            self.assertEqual(len(result['objects']), 3)
            with self.assertRaises(AuthoringFormError) as err:
                bridge.read_sample(None, version_id=io['version']['version_id'], source=source,
                    user_id='u', is_admin=False, names=['模型猜测名称'])
            self.assertEqual(err.exception.code, 'bridge_name_not_in_sample')

    def test_literal_names_interface_matches_compiled_source_identity(self):
        cp, caps, c = fixture('exact_names')
        source = bridge.source_map(caps)['pdf_order_rows']
        declaration = bridge.compile_bridge(cp,c,caps,name='合成')['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']
        with readers() as io:
            with patch.object(bridge, '_owned_context', return_value=(dict(revision=1,generation_json={}),cp,caps)):
                preview = bridge.preview(None, form_draft_id='form',
                    payload=dict(expected_revision=1,confirmation=c), user_id='u')
            with patch('app.services.patient_record_run_context.revalidate', return_value=(None,io['version'],None)):
                actual, _ = snapshots.bound_source_rows(None, dict(parse_run_id='p',structure_id='s'), declaration)
        self.assertEqual({o['object_id'] for o in preview['objects']}, set(actual['objects']))
        self.assertEqual(preview['identity'], actual['identity'])

    def test_selection_receipt_and_sample_change_guards_survive_pdf_author_scope(self):
        cp, caps, c = fixture('author_scope')
        answer = bridge.core_answers(cp)['C2']['range']
        proposal = scope.proposal(cp, caps, dict(status='suggested', source_id='pdf_order_rows',
            field_values={}, author_quote=answer, unsupported_conditions=[],
            nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None))
        c['target']['scope_proposal_hash'] = proposal['proposal_hash']
        with readers():
            receipts = bridge.validate_samples(None, c, caps, user_id='u', is_admin=False,
                checkpoint=cp, target_suggestion=proposal)
            self.assertIn('selection', receipts[0])
            self.assertEqual(receipts[0]['selection']['included_count'], 3)
            changed = deepcopy(receipts)
            changed[0]['selection']['decisions_hash'] = 'changed'
            with self.assertRaises(AuthoringFormError) as err:
                bridge.validate_samples(None, c, caps, user_id='u', is_admin=False,
                    checkpoint=cp, target_suggestion=proposal, prior=changed)
            self.assertEqual(err.exception.code, 'bridge_sample_changed')

    def test_source_kind_mismatch_is_rejected_before_either_material_reader(self):
        _, caps, _ = fixture()
        for source_id, actual_kind in [('pdf_order_rows','mda_medcase'), ('orders','pdf')]:
            with self.subTest(source_id=source_id), readers(actual_kind) as io:
                with self.assertRaises(AuthoringFormError) as err:
                    bridge.read_sample(None, version_id=io['version']['version_id'],
                        source=bridge.source_map(caps)[source_id], user_id='u', is_admin=False)
                self.assertEqual(err.exception.code, 'bridge_source_mismatch')
                io['load'].assert_not_called()
                io['his'].assert_not_called()

    def test_acl_rejection_prevents_pdf_loading_and_unmapped_or_incomplete_pdf_is_explicit(self):
        _, caps, _ = fixture()
        source = bridge.source_map(caps)['pdf_order_rows']
        with readers() as io:
            io['acl'].side_effect = PermissionError('denied')
            with self.assertRaises(PermissionError):
                bridge.read_sample(None, version_id=io['version']['version_id'], source=source, user_id='u', is_admin=False)
            io['load'].assert_not_called()
        with readers() as io:
            with self.assertRaises(AuthoringFormError) as err:
                bridge.read_sample(None, version_id=io['version']['version_id'],
                    source={k:v for k,v in source.items() if k != 'pdf_tables'}, user_id='u', is_admin=False)
            self.assertEqual(err.exception.code, 'bridge_source_unavailable')
            io['load'].assert_not_called()
        sample = material()
        sample['units'] = []
        with readers(sample=sample) as io:
            with self.assertRaises(AuthoringFormError) as err:
                bridge.read_sample(None, version_id=io['version']['version_id'], source=source, user_id='u', is_admin=False)
            self.assertEqual(err.exception.code, 'bridge_source_incomplete')
            self.assertEqual(err.exception.detail['coverage_gaps'][0]['code'], 'no_table_units')

    def test_compile_freezes_pdf_background_without_broadening_his_target(self):
        for target, background in [('pdf_order_rows',['orders']), ('orders',['pdf_order_rows']),
                                   ('pdf_order_rows',['pdf_order_rows','orders'])]:
            with self.subTest(target=target, background=background):
                cp, caps, c = fixture(target=target, background=background)
                before = deepcopy(caps)
                compiled = bridge.compile_bridge(cp, c, caps, name='合成混合来源')
                spec = compiled['candidate']['skill_spec']
                rows = spec['output_schema']['result_contract']['source_rows']
                SourceRows.model_validate(rows)
                from app.schemas.general_authoring import SkillDraftSpec
                from app.services.general_authoring_service import _draft_skill_config
                from app.services.per_check_packet_contract import validate_packet_declaration
                SkillDraftSpec.model_validate(spec, context={'inherited_bundle':True})
                validate_packet_declaration(dict(runtime_mode=spec['runtime_mode'],
                    execution_protocol=spec['execution_protocol'], input_schema=spec['input_schema'],
                    output_schema=spec['output_schema'], logic_notes=spec['system_prompt'],
                    bundle_files=spec['bundle_files'], skill_config=_draft_skill_config(compiled['candidate']),
                    evidence_required=True))
                self.assertEqual(rows['pdf_tables'], bridge.source_map(caps)['pdf_order_rows']['pdf_tables'])
                self.assertEqual(rows['selections'][0]['data_types'], bridge.source_map(caps)[target]['data_types'])
                self.assertEqual(len(rows['selections']), 1)
                self.assertEqual([s['data_types'] for s in spec['material_plan']['fact_preparation']['source_sets']],
                    [bridge.source_map(caps)[sid]['data_types'] for sid in background])
                self.assertEqual(caps, before)

    def test_pdf_preview_handles_structural_exclusions_without_inventing_data_rows(self):
        cp, caps, c = fixture('exact_names')
        row = dict(revision=1, generation_json={})
        with readers(), patch.object(bridge, '_owned_context', return_value=(row,cp,caps)):
            result = bridge.preview(None, form_draft_id='form',
                payload=dict(expected_revision=1, confirmation=c), user_id='u')
        self.assertEqual(result['object_count'], 3)
        self.assertEqual(len(result['selection_samples']), 3)
        self.assertTrue(all(s['name'] in ['合成甲40mg','未知原格😀'] for s in result['selection_samples']))

    def test_pdf_text_declaration_uses_declared_loader_without_inventing_table_mappings(self):
        cp, caps, c = fixture('author_scope')
        source = deepcopy(next(s for s in snapshots.authoring_bridge_sources(None, user_id='u', is_admin=False)['sources']
            if s['id'] == 'pdf_diagnosis_entries'))
        caps['sources'].append(source)
        c.update(capabilities_hash=bridge.capabilities_hash(caps), background_source_ids=[])
        quote = bridge.core_answers(cp)['C2']['range']
        proposal = scope.proposal(cp, caps, dict(status='suggested', source_id=source['id'], field_values={},
            author_quote=quote, unsupported_conditions=[], nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None))
        c['target'].update(source_id=source['id'], scope_proposal_hash=proposal['proposal_hash'])
        declaration = bridge.compile_bridge(cp, c, caps, name='合成文字来源', target_suggestion=proposal)[
            'candidate']['skill_spec']['output_schema']['result_contract']['source_rows']
        self.assertNotIn('pdf_tables', declaration)
        self.assertEqual(declaration['selections'][0]['raw_projection'], source['raw_projection'])
        expected = deepcopy(declaration)
        expected['selections'][0]['field_value_sets'] = {}
        self.assertEqual(SourceRows.model_validate(declaration).model_dump(), expected)
        with readers() as io, patch.object(pdf, 'load_declared_material', return_value=material()) as load, \
                patch.object(pdf, 'enumerate_declared_source_rows', return_value=dict(complete=True, coverage_gaps=[],
                    identity={'synthetic': True}, objects={}, decisions=[])) as enum:
            result = bridge.read_sample(None, version_id=io['version']['version_id'], source=source,
                user_id='u', is_admin=False, selection=declaration['selections'][0])
            self.assertEqual(load.call_args.args[2], declaration)
            self.assertEqual(enum.call_args.args[1], declaration)
            io['load'].assert_not_called()
            io['his'].assert_not_called()
            self.assertEqual(result['identity'], {'synthetic': True})

    def test_his_compiler_remains_closed_and_has_no_pdf_mapping(self):
        cp = checkpoint('medication')
        caps = FIX['capabilities']()
        c = confirmation(cp)
        c['target'].update(mode='exact_names', exact_names=['合成原名'],
            sample_version_ids=['00000000-0000-0000-0000-000000000002'])
        rows = bridge.compile_bridge(cp,c,caps,name='HIS')['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']
        self.assertNotIn('pdf_tables', rows)
        self.assertNotIn('known_values', rows['selections'][0]['exact_names'])
        selection = rows['selections'][0]
        loc = selection['source_locator']
        compiled = bridge.compile_bridge(cp,c,caps,name='HIS')
        body = compiled['candidate']['skill_spec']['system_prompt']
        self.assertEqual(hashlib.sha256(body[loc['start']:loc['end']].encode()).hexdigest(), loc['text_hash'])


if __name__ == '__main__':
    unittest.main()
