from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from app.schemas.authoring_form import AuthoringFormInput, DecisionConfirmation
from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_rules import rules_hash
from app.services.sandbox_backend_adapter import _model_skill_view, DockerSandboxSession, NsjailSandboxSession

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'decision_rules'


class DecisionLifecycleTests(unittest.TestCase):
    def test_reference_membership_hash_qualifies_only_new_protocol_fingerprints(self):
        from app.services.skill_reference_scope_service import SCHEMA, scope_hash
        legacy = lifecycle.version_fingerprint(self.version)
        harmless = {**self.version, 'authoring_meta': {'unrelated_audit':'value'}}
        self.assertEqual(lifecycle.version_fingerprint(harmless), legacy)
        basis = dict(schema_version=SCHEMA, members=[], hash=scope_hash([]), source={}, baseline={})
        new = {**self.version, 'authoring_meta':{'reference_basis':basis}}
        self.assertNotEqual(lifecycle.version_fingerprint(new), legacy)
        m = dict(doc_id='new',file_id='file',identity='signature',binding_role='reference',binding_scope='specific_skill',enabled=True,priority=0)
        other = deepcopy(new); other['authoring_meta']['reference_basis'].update(members=[m],hash=scope_hash([m]))
        self.assertNotEqual(lifecycle.version_fingerprint(other), lifecycle.version_fingerprint(new))

    def setUp(self):
        self.rule = json.loads((FIXTURES/'a_drug_selection.json').read_text())
        self.form = AuthoringFormInput(decision=self.rule)
        self.form.decision_chapter_reviews = {c['id']: c['content_hash'] for c in lifecycle.chapters(self.form)}
        self.form.decision_confirmation = DecisionConfirmation(rules_hash=rules_hash(self.rule),
            questions_hash=lifecycle.questions_hash([]),confirmed_by='author',confirmed_at='now')
        self.spec = dict(bundle_files=[],output_schema={})
        lifecycle.compile_rules(self.form,self.spec)
        self.payload = self.spec['bundle_files'][0]['content'].encode()
        self.version = {'output_schema':self.spec['output_schema']}

    def test_canonical_hash_single_source_and_alias_roundtrip(self):
        self.assertEqual(lifecycle.verify_file(self.version,self.payload),lifecycle.data(self.rule))
        self.assertEqual(rules_hash(json.loads(self.payload)),self.spec['output_schema']['decision_rules']['sha256'])
        self.assertNotIn('inputs',self.spec['output_schema']['decision_rules'])
        for fixture in ('b_record_quality','stress_ulcer'):
            obj=json.loads((FIXTURES/(fixture+'.json')).read_text())
            f=AuthoringFormInput(decision=obj)
            self.assertEqual(rules_hash(AuthoringFormInput.model_validate(f.model_dump()).decision),rules_hash(obj))

    def test_previous_executor_packages_still_read_but_ref_select_requires_new_declaration(self):
        from app.services.decision_rules_lifecycle import verify_file, canonical_json
        from app.services.decision_rules.common import data, rules_hash, EXECUTOR_VERSION
        for fixture in ['a_drug_selection','select_branch_score']:
            rules=json.loads((FIXTURES/(fixture+'.json')).read_text())
            version={'output_schema':{'decision_rules':dict(schema_version='decision/v1',path=lifecycle.RULE_PATH,
                sha256=rules_hash(rules),executor_version='decision-executor/1.2.0')}}
            payload=canonical_json(data(rules))
            if fixture=='a_drug_selection':
                self.assertEqual(verify_file(version,payload),data(rules))
            else:
                with self.assertRaises(ValueError):
                    verify_file(version,payload)
                version['output_schema']['decision_rules']['executor_version']=EXECUTOR_VERSION
                self.assertEqual(verify_file(version,payload),data(rules))

    def test_missing_tampered_undeclared_and_unsupported_rejected(self):
        for payload in (None,b'{}',b'not json'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                lifecycle.verify_file(self.version,payload)
        with self.assertRaisesRegex(ValueError,'缺少评分规则声明'):
            lifecycle.verify_file({},self.payload)
        bad=deepcopy(self.version)
        bad['output_schema']['decision_rules']['schema_version']='decision/v999'
        with self.assertRaisesRegex(ValueError,'当前执行器不支持'):
            lifecycle.declaration(bad)
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        with self.assertRaisesRegex(ValueError,'当前执行器不支持'):
            run_tool_runtime_agent(run_id='no-run',system_prompt='',user_input='',bound_files=[],agent_policy={},version_meta=bad)
        bad=deepcopy(self.version)
        bad['output_schema']['decision_rules']['executor_version']='decision-executor/999'
        with self.assertRaisesRegex(ValueError,'当前执行器不支持'):
            lifecycle.declaration(bad)

    def test_sandbox_views_both_adapters_exclude_rules_and_aliases(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            (root/'rules').mkdir()
            (root/lifecycle.RULE_PATH).write_bytes(self.payload)
            (root/'SKILL.md').write_text('作者正文')
            (root/'leak.json').symlink_to(root/lifecycle.RULE_PATH)
            (root/'alias').symlink_to(root/'rules',target_is_directory=True)
            for adapter in (DockerSandboxSession,NsjailSandboxSession):
                session=adapter(image='test',input_dir=temp,skill_dir=temp)
                try:
                    view=Path(session._skill_view.name)
                    self.assertFalse((view/'rules').exists())
                    self.assertFalse((view/'alias').exists())
                    self.assertFalse((view/'leak.json').exists())
                    self.assertEqual((view/'SKILL.md').read_text(),'作者正文')
                    (root/lifecycle.RULE_PATH).write_text('changed')
                    self.assertFalse((view/'rules').exists())
                finally:
                    session._skill_view.cleanup()
            self.assertTrue((root/'rules').exists())

    def test_shared_publish_gate_and_record_gate_are_both_called(self):
        from app.services.skill_normalizer.publish_gate import assert_child_completion_contract
        with patch('app.services.decision_rules_lifecycle.assert_publish_ready',side_effect=ValueError('评分规则未确认')):
            with self.assertRaisesRegex(ValueError,'评分规则未确认'):
                assert_child_completion_contract(None, self.version,caller='test')
        with patch('app.services.decision_rules_lifecycle.assert_publish_ready') as rule_gate, patch(
                'app.services.patient_record_publish_service.assert_encounter_publish_ready',side_effect=ValueError('管理员核对')):
            with self.assertRaisesRegex(ValueError,'管理员核对'):
                assert_child_completion_contract(None,{},caller='test')
            rule_gate.assert_called_once()

    def test_offline_release_hash_validation(self):
        from tests.unit.test_general_skill_release_codec import fixture, seal
        from app.services.general_skill_release_codec import validate_general_skill_payload
        from app.services.content_release_contract import sha256_uri, ContentReleaseError
        payload=fixture()
        payload['version']['output_schema']['decision_rules']=self.spec['output_schema']['decision_rules']
        bundle={lifecycle.RULE_PATH:self.payload}
        payload['bundle_files'].append(dict(path=lifecycle.RULE_PATH,size_bytes=len(self.payload),sha256=sha256_uri(self.payload)))
        seal(payload)
        asset=dict(asset_type='skill',family='general_skill',asset_key='skill:general_fixture',content_hash=payload['content_hash'],dependencies=[])
        validate_general_skill_payload(payload,asset=asset,manifest_assets=[asset],bundle_bytes=bundle)
        bad=deepcopy(payload)
        bad['version']['output_schema']['decision_rules']['sha256']='0'*64
        seal(bad)
        asset['content_hash']=bad['content_hash']
        with self.assertRaises(ContentReleaseError):
            validate_general_skill_payload(bad,asset=asset,manifest_assets=[asset],bundle_bytes=bundle)

    def test_rules_directory_is_a_supported_host_owned_bundle(self):
        from app.services.compatibility_scanner import scan_bundle
        from app.services.github_import_service import _detect_bundle
        entries=[dict(path='SKILL.md',type='blob',size=10),dict(path=lifecycle.RULE_PATH,type='blob',size=len(self.payload))]
        result=scan_bundle('# 普通能力',entries)
        self.assertNotEqual(result.status,'incompatible')
        self.assertEqual(result.suggested_runtime_mode,'deep_agent')
        self.assertEqual(result.suggested_execution_protocol,'tool_runtime_v1')
        self.assertTrue(_detect_bundle(entries)['is_bundle'])

    def test_rule_changes_refresh_package_checksums_after_manifest(self):
        from app.services.authoring_bundle_asset_service import freeze_bundle, compose_bundle
        from app.services.portable_method_package_contract import build_checksums_manifest, validate_checksums_manifest
        from app.services.authoring_form_assembler import serialize_form_skill_md
        skill=serialize_form_skill_md('测试','作者正文').encode()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            original={'SKILL.md':skill,lifecycle.RULE_PATH:self.payload}
            original['checksums.json']=json.dumps(build_checksums_manifest(original)).encode()
            for path,blob in original.items():
                target=root/path
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(blob)
            baseline=freeze_bundle(root,skill_id='s',version_id='v')
            composed=compose_bundle(baseline,skill_md=skill,text_files={lifecycle.RULE_PATH:self.payload.decode()},declarations=self.version)
            self.assertIn('skill.pkg.json',composed.files)
            self.assertFalse(validate_checksums_manifest(json.loads(composed.files['checksums.json']),composed.files))
