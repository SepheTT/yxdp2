"""PR5 candidate surface, bounded external runbook and real offline DOM flow."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
from app.services import content_release_service as service
from app.services.content_release_contract import ContentReleaseError
from tests.unit import test_content_release_general_export as export_fixtures

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('content_e2e', ROOT / 'tasks/platform-capability/acceptance/content-release-general-skills-e2e.py')
e2e = importlib.util.module_from_spec(spec); spec.loader.exec_module(e2e)


class CandidateTests(unittest.TestCase):
    def fixture(self, batch=True):
        # Reuse public exact-byte export fixture, including the frozen child.
        helper = export_fixtures.GeneralExportTests(); helper.setUp(); self.addCleanup(helper.doCleanups)
        if batch: helper.batch()
        row = {**helper.skill, **helper.version, 'skill_name': '普通逐项', 'execution_profile': 'general_flexible'}
        closure = helper.export()
        # Stop fixture query mocks so the real candidate owner reads our inventory.
        helper.doCleanups()
        return row, closure

    def candidates(self, rows, closure):
        with patch.object(service, 'fetch_all', side_effect=[rows, [], []]), \
             patch.object(service, '_resolve_general_release_closure', return_value=(closure, {})) as resolve:
            result = service.list_content_release_candidates(None)
        return result, resolve

    def test_exact_general_candidate_and_automatic_batch_summary(self):
        row, closure = self.fixture()
        result, resolve = self.candidates([row], closure)
        item = result['groups'][0]['items'][0]
        self.assertEqual(item['selection']['skill_version_id'], row['skill_version_id'])
        self.assertEqual(item['snapshot_digest'], row['snapshot_digest'])
        self.assertEqual(item['dependencies'][0]['source_refs']['skill_version_id'], 'batch-v1')
        self.assertEqual(item['dependencies'][0]['family'], 'general_workflow_v2')
        self.assertIn(e2e.CAPABILITY, result['schema_capabilities'])
        self.assertEqual(resolve.call_count, 1)

    def test_no_latest_following_duplicate_or_unrelated_nested_workflow(self):
        row, closure = self.fixture(False)
        workflow = dict(row, skill_id='unrelated', runtime_mode='workflow', compiled_dsl_json='{"format":"general_workflow_v2"}')
        result, resolve = self.candidates([row, row, workflow, dict(row, skill_id='clinical', execution_profile='medical_strict', runtime_adapter=None)], closure)
        self.assertEqual(len(result['groups'][0]['items']), 1)
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(result['groups'][2]['items'], [])

    def test_missing_snapshot_and_hash_drift_stay_visible_but_unselectable(self):
        row, _ = self.fixture(False)
        for code in ('general_skill_snapshot_required', 'general_skill_snapshot_hash_mismatch', 'general_skill_batch_judge_mismatch'):
            with patch.object(service, 'fetch_all', side_effect=[[row], [], []]), \
                 patch.object(service, '_resolve_general_release_closure', side_effect=ContentReleaseError(code)):
                item = service.list_content_release_candidates(None)['groups'][0]['items'][0]
            self.assertEqual(item['error_code'], code)
            self.assertTrue(item['unavailable_reason'])
            self.assertNotIn('content_hash', item)

    def test_document_hash_and_id_summary_comes_from_verified_closure(self):
        row, closure = self.fixture(False)
        prefix = 'payload/doc'
        doc = service.ContentAssetPayload(dict(family='uploaded_knowledge', asset_key='kb:doc', content_hash='hash', payload_prefix=prefix,
            source_identity={'doc_id':'doc','file_sha256':'a'*64}), {prefix+'/asset.json':json.dumps({'doc_title':'原始资料','source_sha256':'a'*64}).encode()})
        result, _ = self.candidates([row], [doc, *closure])
        self.assertEqual(result['groups'][0]['items'][0]['dependencies'][0]['source_sha256'], 'a'*64)

    def test_build_identity_uses_the_same_owner_as_target_preflight(self):
        with patch.object(service, 'fetch_all', side_effect=[[], [], []]), \
             patch('app.services.content_deployment_service.current_build_git_commit', return_value='b'*40):
            self.assertEqual(service.list_content_release_candidates(None)['suggested_target_git_commit'], 'b'*40)


class RunbookTests(unittest.TestCase):
    def contract(self):
        return {'checks':[dict(check_id=f'check_{i}', assessed_basis_roles=['object_original','reference_original'],
            scope_basis_roles=['object_original'], no_concern_basis_roles=['object_original','reference_original'] if i==8 else ['object_original']) for i in range(1,9)]}

    def report(self):
        return dict(schema_version='check_items/v1', completion=dict(expected_pairs=8,addressed_pairs=8,model_submitted_pairs=8,host_missing_pairs=0),
            items=[dict(check_id=f'check_{i}',conclusion_code='no_concern',basis_status=dict(object_original='verified',reference_original='verified'),
                basis=[dict(role='reference_original',document_id='target-doc',quote='原文',start=0,end=2)]) for i in range(1,9)])

    def test_target_allowlist_and_source_separation(self):
        self.assertEqual(e2e.target_url(e2e.TARGET), e2e.TARGET)
        for url in ('http://myclaw-test.chocwell.com/api/v1', 'https://production.example/api/v1', e2e.TARGET+'?x=1'):
            with self.assertRaises(ValueError): e2e.target_url(url)
        self.assertEqual(e2e.source_url('http://127.0.0.1:8000/api/v1'), 'http://127.0.0.1:8000/api/v1')
        for url in ('http://production/api/v1', e2e.TARGET, 'https://user:secret@middle/api/v1'):
            with self.assertRaises(ValueError): e2e.source_url(url)

    def test_model_start_requires_explicit_permission_and_no_budget_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = e2e.Runner(Path(temp), SimpleNamespace(url='source'), SimpleNamespace(url=e2e.TARGET))
            runner.item = lambda family: {'target_refs': {'skill_id':'s','skill_version_id':'v'}}
            with self.assertRaisesRegex(ValueError, 'allow-model'):
                runner.proof('single', SimpleNamespace(resume_run_id=None, allow_model=False, wait_seconds=1))
            runner.state['single_start_pending'] = True
            with self.assertRaisesRegex(ValueError, '禁止重发'):
                runner.proof('single', SimpleNamespace(resume_run_id=None, allow_model=True, wait_seconds=1))

    def test_model_count_host_fill_and_original_check8_roles(self):
        report, contract = self.report(), self.contract()
        self.assertEqual(e2e.check_report(report, contract, {'target-doc'})['model_items'], 8)
        report['items'][-1]['basis_status']['reference_original'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'verified'): e2e.check_report(report, contract, {'target-doc'})
        report = self.report(); report['completion']['host_missing_pairs'] = 1
        with self.assertRaisesRegex(ValueError, 'zero host'): e2e.check_report(report, contract, {'target-doc'})

    def test_manual_required_is_preserved_and_source_ids_rejected(self):
        report = self.report(); report['items'][0].update(conclusion_code='manual_required', basis_status={}, basis=[])
        self.assertEqual(e2e.check_report(report, self.contract(), {'target-doc'})['manual'], 1)
        with self.assertRaisesRegex(ValueError, 'source document'): e2e.check_report(self.report(), self.contract(), {'source-doc'})

    def test_resume_does_not_issue_a_second_preview_post(self):
        calls=[]
        class Fake:
            url=e2e.TARGET
            def json(self, path, **kw):
                calls.append((path,kw));return dict(skill_id='s',skill_version_id='v',run_purpose='studio_eval',status='failed')
        with tempfile.TemporaryDirectory() as temp:
            runner=e2e.Runner(Path(temp),SimpleNamespace(url='source'),Fake())
            runner.item=lambda family: {'target_refs':{'skill_id':'s','skill_version_id':'v'}}
            runner.state['single_run_id']='existing'
            with self.assertRaisesRegex(ValueError,'真实运行失败'):
                runner.proof('single',SimpleNamespace(resume_run_id=None,allow_model=False,wait_seconds=1))
        self.assertEqual(calls, [('/skill-editor/previews/existing', {})])

    def test_evidence_cannot_be_reused_for_another_source(self):
        with tempfile.TemporaryDirectory() as temp:
            runner=e2e.Runner(Path(temp),SimpleNamespace(url='source'),SimpleNamespace(url=e2e.TARGET));runner.save()
            with self.assertRaisesRegex(ValueError,'另一个环境'):
                e2e.Runner(Path(temp),SimpleNamespace(url='other'),SimpleNamespace(url=e2e.TARGET))

    def test_pending_is_durable_before_network_start(self):
        class Fake:
            url=e2e.TARGET
            def open(self, *args, **kwargs): raise OSError('lost before headers')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); file=root/'input.json';file.write_text(json.dumps({'inputs':{'input':'脱敏材料'}}))
            runner=e2e.Runner(root,SimpleNamespace(url='source'),Fake())
            runner.item=lambda family: {'target_refs':{'skill_id':'s','skill_version_id':'v'}}
            with self.assertRaisesRegex(OSError,'lost'):
                runner.proof('single',SimpleNamespace(resume_run_id=None,allow_model=True,input=str(file),wait_seconds=1))
            self.assertTrue(json.loads((root/'state.json').read_text())['single_start_pending'])

    def test_source_bundle_binary_and_inventory_drift_are_rejected(self):
        def zipped(files):
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w') as z:
                for k,v in files.items(): z.writestr(k,v)
            return out.getvalue()
        release=zipped({'manifest.json':json.dumps({'assets':[{'family':'general_skill','payload_prefix':'p'}]}),
            'p/bundle/SKILL.md':b'original','p/bundle/assets/file.bin':b'\x00\xff'})
        original=zipped({'bundle/SKILL.md':b'original','bundle/assets/file.bin':b'\x00\xff'})
        e2e.Runner.check_bundle(release,original)
        for files in ({'bundle/SKILL.md':b'changed','bundle/assets/file.bin':b'\x00\xff'}, {'bundle/SKILL.md':b'original'}):
            with self.assertRaisesRegex(ValueError,'bytes/path'): e2e.Runner.check_bundle(release,zipped(files))

    def test_platform_excel_matches_reason_recommendation_and_model_counts(self):
        from openpyxl import Workbook
        summary={'items':[{'item_index':0,'result':{'check_items_report':{'items':[{'check_label':'检查','reason':'理由','recommendation':'建议'}]}}}]}
        book=Workbook();book.active.title='1-逐项明细';book.active.append(['header']*9);book.active.append(['','','','检查','','','','理由','建议'])
        state=book.create_sheet('1-检查状态');state.append(['header']*7);state.append(['','','','','',8,0])
        out=io.BytesIO();book.save(out);e2e.Runner.check_excel(out.getvalue(),summary)
        summary['items'][0]['result']['check_items_report']['items'][0]['reason']='changed'
        with self.assertRaisesRegex(ValueError,'持久化'): e2e.Runner.check_excel(out.getvalue(),summary)

    def test_read_only_import_and_cli_refuses_implicit_execution(self):
        result=subprocess.run([os.sys.executable,str(ROOT/'tasks/platform-capability/acceptance/content-release-general-skills-e2e.py'),
            'discover','--source','http://127.0.0.1:8000/api/v1','--evidence-dir','/tmp/should-not-create-pr5'],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0);self.assertIn('--execute',result.stderr)


class FrontendTests(unittest.TestCase):
    def test_actual_page_and_transport_dom(self):
        frontend=ROOT/'frontend';deps=Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend/'node_modules')
        for file in ('src/components/content-release/ContentReleasePage.dom.test.tsx','src/lib/content-validation.test.ts'):
            result=subprocess.run([str(deps/'.bin/tsx'),file],cwd=frontend,env=dict(os.environ,NODE_PATH=str(deps)),capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertNotIn('fail 1',result.stdout)
