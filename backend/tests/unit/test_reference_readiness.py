"""Missing references preserve launch, supported findings and explicit gaps."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import reference_readiness_service as readiness
from app.services import general_authoring_service as authoring
from app.services import skill_reference_scope_service as refs
from app.services import document_identity_extractor as identity
from app.services.check_result_completion import for_saved_run
from tests.unit import test_skill_reference_identity as reference_fixture


class ReadabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'label.pdf'
        self.path.write_bytes(b'original')
        self.row = dict(doc_id='doc', source_file_id='file', original_name='英文说明书.pdf',
            index_status='success', is_searchable=True, source_version_state='current',
            active_parse_run_id='parse', active_retrieval_projection_id='projection', doc_type='drug_label')
        self.enterContext(patch('app.core.storage.require_local_path', return_value=self.path))

    def test_no_active_chunks_is_unavailable(self):
        with patch.object(readiness, 'fetch_one', return_value=None):
            self.assertEqual(readiness.unavailable(None, self.row)['reason_code'], 'reference_no_active_chunks')

    def test_missing_file_is_unavailable_even_with_chunks(self):
        self.path.unlink()
        with patch.object(readiness, 'fetch_one', return_value={'ok':1}):
            self.assertEqual(readiness.unavailable(None, self.row)['reason_code'], 'reference_file_unavailable')

    def test_english_and_other_heading_spellings_preserve_fragment_readability(self):
        for sections in ([], [dict(section_name='用法用量', state='missing')],
                         [dict(section_name='用法用量', state='unlocatable',reason_codes=['label_order_unreliable'])]):
            with self.subTest(sections=sections), patch.object(authoring, 'fetch_one', return_value=dict(self.row, file_id='file',source_channel='library_upload')), \
                 patch.object(identity, 'load_document', return_value=self.row), \
                 patch.object(identity, 'live_sections', return_value=sections), \
                 patch.object(readiness, 'fetch_one', return_value={'ok':1}):
                bound = authoring._resolve_resources(None, resources=[dict(file_id='file',role='reference')],user_id='user',is_admin=True)[0]
                self.assertTrue(bound['readable'])
                self.assertIsNone(bound['unavailable'])
                self.assertIn('仍可检索和按片段读取原文', bound['warnings'][0])
                if sections and sections[0].get('reason_codes') == ['label_order_unreliable']:
                    self.assertIn('章节顺序异常', bound['warnings'][0])

    def test_existing_english_dose_and_population_sets_do_not_gain_false_chinese_gaps(self):
        from app.services.document_retrieval_projection_service import chunk_text_hash
        text = '2 DOSAGE AND ADMINISTRATION\nGive the prescribed dose.\n8 USE IN SPECIFIC POPULATIONS\n8.4 Pediatric Use\nPediatric evidence.'
        chunk = dict(chunk_id='c',source_unit_id='u',page_no=1,text=text,
            source_ref=dict(char_start=0,char_end=len(text)), evidence_text_hash=chunk_text_hash(text))
        sections = identity._locate_sections(self.row, [chunk])
        self.assertTrue(any(s['section_name']=='DOSAGE AND ADMINISTRATION' and s['state']=='ready' for s in sections))
        self.assertFalse(any(s['section_name'] in ('用法用量','儿童用药') and s['state']=='missing' for s in sections))

    def test_healthy_resources_keep_readable_state_without_warning(self):
        with patch.object(authoring, 'fetch_one', return_value=dict(self.row,file_id='file',source_channel='library_upload')), \
             patch.object(identity, 'load_document', return_value=self.row), \
             patch.object(identity, 'live_sections', return_value=[dict(state='ready')]), \
             patch.object(readiness, 'fetch_one', return_value={'ok':1}):
            bound = authoring._resolve_resources(None, resources=[dict(file_id='file',role='reference')],user_id='user',is_admin=True)[0]
        self.assertTrue(bound['readable'])
        self.assertEqual(bound['warnings'], [])
        self.assertEqual(readiness.prompt([]), '')

    def test_preparation_displays_resource_warning_in_notices_not_errors(self):
        from app.schemas.authoring_form import AuthoringFormInput
        from app.services import authoring_form_compile_service as compile
        form = AuthoringFormInput(name='检查',purpose='检查材料',input='输入材料',output='输出结果',basis_file_ids=['file'])
        warning = '资料“说明书.pdf”不可用：没有可读取的激活原文切片；涉及它的判断待人工核对。'
        with patch.object(compile, 'make_brief', return_value=dict(platform_gaps=[])), \
             patch.object(compile, 'operation_requirements', return_value=([],[])):
            errors, notices, _, _ = compile.deterministic_form_checks(form, {},
                [dict(file_id='file',readable=False,warnings=[warning])],bundle=[],asset_errors=[])
        self.assertEqual(errors, [])
        self.assertIn(warning, notices)


class LaunchReadinessTests(unittest.TestCase):
    setUp = reference_fixture.ReferenceIdentityTests.setUp
    make_basis = reference_fixture.ReferenceIdentityTests.make_basis
    install_basis = reference_fixture.ReferenceIdentityTests.install_basis
    query = reference_fixture.ReferenceIdentityTests.query

    def freeze(self):
        options = {}
        docs, _ = refs.freeze(self.conn,skill_id='skill',version=self.version,user_id='user',is_admin=True,
            run_purpose='studio_eval',options=options,run_id='run')
        return docs, options

    def test_one_unavailable_reference_launches_and_freezes_reason_for_model_and_detail(self):
        other = dict(self.basis['members'][0], doc_id='healthy',file_id='healthy-file')
        self.basis['members'].append(other)
        self.basis['hash'] = refs.scope_hash(self.basis['members'])
        self.install_basis(self.basis)
        missing = readiness.gap(dict(doc_id='doc',file_id='file',doc_title='说明书.pdf'), 'reference_no_active_chunks')
        with patch.object(refs, '_document', side_effect=lambda conn, doc: dict(self.document,doc_id=doc)), \
             patch.object(refs, '_matches_identity', return_value=True), \
             patch.object(refs,'fetch_all',side_effect=lambda conn, sql, params: [dict(doc_id='doc' if params[0]=='file' else 'healthy')]), \
             patch('app.services.library_access_service.resolve_readable_doc_ids', return_value=['healthy','doc']), \
             patch.object(authoring, '_resolve_resources', side_effect=lambda conn, **kw: [dict(doc_id='doc',unavailable=missing)]
                 if kw['resources'][0]['file_id']=='file' else [dict(doc_id='healthy')]):
            docs, options = self.freeze()
        self.assertEqual(docs, ['doc','healthy'])
        self.assertIn(refs.RUN_KEY, options)
        self.assertEqual(self.version['_unavailable_references'], [missing])
        self.assertIn('待人工核对', readiness.prompt(self.version['_unavailable_references']))
        self.assertIn(missing['reason'], readiness.prompt(self.version['_unavailable_references']))
        completion = for_saved_run(dict(run_id='run',status='success',
            skill_version_snapshot_json=json.dumps(dict(_unavailable_references=[missing]))))
        self.assertFalse(completion['can_claim_clear'])
        self.assertEqual(completion['manual_count'], 1)
        self.assertIn('说明书.pdf', completion['runtime_limits']['message'])
        self.assertIn(missing['reason'], completion['runtime_limits']['message'])

    def test_all_unavailable_still_launches(self):
        missing = readiness.gap(dict(doc_id='doc',file_id='file',doc_title='说明书.pdf'), 'reference_file_unavailable')
        with patch.object(authoring, '_resolve_resources', return_value=[dict(doc_id='doc',unavailable=missing)]):
            docs, _ = self.freeze()
        self.assertEqual(docs, ['doc'])
        self.assertEqual(self.version['_unavailable_references'], [missing])

    def test_permission_loss_does_not_block_or_expose_unreadable_title(self):
        with patch.object(authoring, '_resolve_resources', side_effect=authoring.ResourceBindingError('无权访问')):
            self.freeze()
        self.assertEqual(self.version['_unavailable_references'][0]['reason_code'], 'reference_access_denied')
        self.assertIn('已绑定资料', self.version['_unavailable_references'][0]['display_name'])

    def test_missing_file_does_not_block_launch(self):
        self.path.unlink()
        docs, _ = self.freeze()
        self.assertEqual(docs, ['doc'])
        self.assertEqual(self.version['_unavailable_references'][0]['reason_code'], 'reference_file_unavailable')

    def test_healthy_launch_is_unchanged(self):
        docs, _ = self.freeze()
        self.assertEqual(docs, ['doc'])
        self.assertEqual(self.version['_unavailable_references'], [])

    def test_existing_floor_keeps_supported_findings_and_downgrades_unsupported_one(self):
        from app.services.common_result_exit_service import submit_result
        from tests.unit.test_evidence_floors import INPUT, REQUIRE, SOURCE, registry
        text = '1. 剂量：不合理。\n2. 给药：不合理\n依据：《通用标准》第3页\n原文：' + SOURCE
        result = submit_result(dict(output=text,status='success'),version=REQUIRE,original_input=INPUT,registry=registry(),run_id='floor-run')
        self.assertEqual(result['status'], 'success')
        findings = result['trace']['evidence_floor']['findings']
        self.assertTrue(findings[0]['gap_reasons'])
        self.assertFalse(findings[1]['gap_reasons'])
        self.assertIn('需人工', result['output'])
        self.assertIn(SOURCE, result['output'])
