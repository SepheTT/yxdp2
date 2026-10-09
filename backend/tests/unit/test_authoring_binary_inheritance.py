"""Host state/agent/candidate boundaries for BIN-PR2 (no model call)."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch
from app.services.authoring_bundle_asset_service import freeze_bundle, restore_bundle, BundleAssetError
from app.services.general_authoring_agent_service import SkillCandidateTools
from app.services import general_authoring_service as apply_owner
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_assembler import serialize_form_skill_md


class BinaryInheritanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.tmp).resolve()
        (self.root/'SKILL.md').write_bytes(b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: code_block_v1\n---\n\nBody\n')
        (self.root/'README.md').write_bytes(b'\xef\xbb\xbfguide\r\n')
        (self.root/'binary.xlsx').write_bytes(b'PK\x03\x04fixture')
        self.frozen = freeze_bundle(self.root, skill_id='s1',version_id='v1')
        self.candidate = dict(object_type='skill',display_name='fixture',description='fixture',skill_spec=dict(
            runtime_mode='deep_agent',system_prompt='Changed',execution_protocol='code_block_v1',
            input_schema={'source':'prompt_editor','fields':[dict(key='input_text',label='输入',type='text',required=True)]},
            output_schema={'source':'prompt_editor','fields':[],'result_contract':{'kind':'text','description':'text','required_keys':[]}},
            bundle_files=[dict(path=p,content=t) for p,t in self.frozen.text_projection]))
        self.session = dict(operation='revise',base={'runtime_mode':'deep_agent'},bundle_asset_state=self.frozen.state())

    def tools(self):
        return SkillCandidateTools(candidate=self.candidate, operation='revise',allowed_resources={},validate=lambda c:[],bundle_assets=self.frozen.summary())

    def test_private_frozen_state_roundtrips_redis_and_not_model_schema(self):
        state = json.loads(json.dumps(self.frozen.state()))
        self.assertEqual(restore_bundle(state), self.frozen)
        self.assertNotIn('source_identity', json.dumps(self.frozen.summary()))
        self.assertEqual(sessions._bundle_candidate_errors(self.session,self.candidate),[])
        forged = deepcopy(self.candidate); forged['bundle_asset_state'] = state
        self.assertEqual(sessions._bundle_candidate_errors(self.session,forged),['asset_candidate_host_state_forbidden'])

    def test_agent_delete_cannot_delete_any_baseline_file_and_can_undo_new_text(self):
        tools = self.tools()
        for path in ('README.md','SKILL.md','binary.xlsx'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError,'asset_delete_requires_user_confirmation'):
                tools.execute('delete_bundle_file',dict(path=path))
        tools.execute('put_bundle_file',dict(path='references/new.md',content='new'))
        tools.execute('delete_bundle_file',dict(path='references/new.md'))
        self.assertEqual(tools.candidate,self.candidate)

    def test_agent_put_readonly_reserved_binary_suffix_case_unicode_and_prefix(self):
        tools = self.tools()
        for path in ('binary.xlsx','new.pdf','new.bin','checksums.json','SKILL.md','../a.md','README.md/child.md','readme.MD'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                tools.execute('put_bundle_file',dict(path=path,content='text'))
        tools.execute('put_bundle_file',dict(path='README.md',content='new guide'))
        self.assertEqual(tools.candidate['skill_spec']['bundle_files'][0]['content'],'new guide')

    def test_empty_projection_is_only_authorized_by_host_inherited_state(self):
        self.candidate['skill_spec']['bundle_files'] = []
        self.assertTrue(sessions.validate_skill_candidate(self.candidate))
        self.assertEqual(sessions.validate_skill_candidate(self.candidate,inherited_bundle=True),[])
        self.assertEqual(sessions._bundle_candidate_errors(self.session,self.candidate),[])
        self.session.pop('bundle_asset_state')
        self.assertIn('asset_session_reopen_required',sessions._bundle_candidate_errors(self.session,self.candidate)[0])

    def test_unique_serializer_quotes_frontmatter_and_preserves_form_original(self):
        import yaml
        draft = dict(draft_id='d',request_id='r',display_name='name: "quoted"\nline',skill_spec=self.candidate['skill_spec'])
        uploads, _ = apply_owner._deep_agent_package_uploads(draft)
        raw = uploads[0].content.decode()
        self.assertEqual(yaml.safe_load(raw.split('---\n')[1])['name'],draft['display_name'])
        draft['form_source'] = {'confirmed': True}
        draft['skill_spec']['system_prompt'] = '  original\r\n\nend '
        uploads, _ = apply_owner._deep_agent_package_uploads(draft)
        self.assertEqual(uploads[0].content,serialize_form_skill_md(draft['display_name'],draft['skill_spec']['system_prompt']).encode())

    def test_apply_package_merge_preserves_bom_crlf_and_checks_complete_quota(self):
        draft = dict(display_name='fixture',skill_spec=self.candidate['skill_spec'],bundle_asset_state=self.frozen.state())
        uploads, composed = apply_owner._deep_agent_package_uploads(draft)
        files = {u.relative_path:u.content for u in uploads}
        self.assertEqual(files['README.md'],(self.root/'README.md').read_bytes())
        self.assertEqual(files['binary.xlsx'],(self.root/'binary.xlsx').read_bytes())
        self.assertEqual({f.path for f in composed.result_files},set(files))
        with patch('app.services.authoring_bundle_asset_service.MAX_PACKAGE_FILES',3):
            draft['skill_spec']['bundle_files'].append(dict(path='new.md',content='new'))
            with self.assertRaisesRegex(BundleAssetError,'asset_file_count_exceeded'):
                apply_owner._deep_agent_package_uploads(draft)

    def test_model_context_carries_only_readonly_paths_and_empty_projection_guidance(self):
        context = json.loads(sessions._skill_context_message({**self.session, 'current_valid_snapshot':self.candidate}, '只改正文'))
        self.assertEqual({f['path'] for f in context['inherited_bundle_files']}, {'SKILL.md','README.md','binary.xlsx'})
        self.assertNotIn(str(self.root),json.dumps(context))
        self.assertNotIn('source_identity',json.dumps(context))
        self.assertNotIn('sha256',json.dumps(context))
        self.assertIn('投影为空也可只改正文',sessions._SKILL_SYSTEM_PROMPT)
