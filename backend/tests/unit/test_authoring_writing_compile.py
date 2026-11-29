"""Writing declarations use the runtime owner throughout the authoring chain."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import unittest
from unittest.mock import MagicMock, patch

from app.services import authoring_form_assembler as assembler
from app.services import authoring_writing as entry
from app.services import general_authoring_service as authoring
from app.services import general_authoring_session_service as sessions
from app.services.material_blocks import record_writing as writing
from tests.unit.test_authoring_entry_writing import confirmed, writing_form


class WritingCompileContracts(unittest.TestCase):
    def candidate(self, titles=('经过', '未决事项')):
        return assembler.assemble_form_candidate(confirmed(writing_form(titles)), checks=[],
            bundle_files=[dict(path='README.md', content='合成使用说明')], resources=[])

    def test_confirmed_writing_compiles_with_the_complete_declaration(self):
        for titles in (('用药经过', '需说明事项'), ('收费过程', '说明', '未决事项'), ('检查检验经过',)):
            with self.subTest(titles=titles):
                candidate = self.candidate(titles)
                self.assertEqual(sessions.validate_skill_candidate(candidate), [])
                spec = candidate['skill_spec']
                self.assertEqual(spec['template']['variant'], 'general_record_check')
                self.assertNotIn('check_items/v1', str(spec))
                self.assertNotIn('检查项和判断规则', spec['system_prompt'])
                config = authoring._draft_skill_config(candidate)
                version = dict(spec, skill_config=config)
                self.assertEqual([s.title for s in writing.declaration(version, complete=True).sections], list(titles))
                self.assertEqual(config['writing_section_requirements'], spec['writing_section_requirements'])

    def test_writing_catalog_does_not_require_the_unused_admin_trial_block(self):
        from dataclasses import replace
        from unittest.mock import patch
        from app.core.config import get_settings
        from app.services.material_blocks.contracts import validate_plan
        from app.services.material_blocks.templates import ADMISSION_ORIGINAL
        from app.services import runtime_capability_catalog_service as capability

        candidate = self.candidate(('写作说明',))
        spec = candidate['skill_spec']
        self.assertEqual(spec['material_plan']['blocks'], [])
        settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        with patch.object(capability, 'get_settings', return_value=settings):
            catalog = capability.build_runtime_capability_catalog(role='member', include_resources=False)
        self.assertEqual(capability.validate_catalog_selection(candidate, catalog), [])
        plan = spec['material_plan']
        without_scope = {key: value for key, value in plan.items() if key != 'reading_scope'}
        with self.assertRaisesRegex(ValueError, 'material_plan_invalid:blocks'):
            validate_plan(without_scope, spec['input_schema'])
        plan['blocks'].append(deepcopy(ADMISSION_ORIGINAL))
        self.assertIn('material_block_unavailable:record.original_pages', capability.validate_catalog_selection(candidate, catalog))

    def test_runtime_owner_rejects_incomplete_or_check_shaped_writing(self):
        spec = entry.writing_declarations(confirmed(writing_form()))
        config = {key: deepcopy(spec[key]) for key in entry.WRITING_FIELDS if key in spec}
        base = dict(deepcopy(spec), skill_config={**config, 'material_plan': deepcopy(spec['material_plan'])})
        invalid = []
        for key in config:
            changed = deepcopy(base)
            changed['skill_config'].pop(key)
            invalid.append(changed)
        for key, value in (('show', 'problems_only'), ('conclusion', dict(label='结论', options=['正常', '异常']))):
            changed = deepcopy(base)
            changed['output_schema']['author_shape'][key] = value
            invalid.append(changed)
        changed = deepcopy(base)
        changed['output_schema']['author_shape']['sections'][0]['cited'] = False
        invalid.append(changed)
        for scope in ({'mode': 'full_bound_source', 'extra': True}, {}, {'mode': 'other'}):
            changed = deepcopy(base)
            changed['skill_config']['material_plan']['reading_scope'] = scope
            invalid.append(changed)
        for key, value in (('evidence_required', False), ('runtime_mode', 'default'),
                ('execution_protocol', 'code_block_v1')):
            changed = deepcopy(base)
            changed[key] = value
            invalid.append(changed)
        for key in ('check_runner', 'object_scope', 'packet_execution'):
            changed = deepcopy(base)
            changed['skill_config'][key] = {}
            invalid.append(changed)
        for contract in ({'kind': 'text'}, {'kind': 'patient_record_report', 'schema_version': 'check_items/v1'}, 'bad'):
            changed = deepcopy(base)
            changed['output_schema']['result_contract'] = contract
            invalid.append(changed)
        for fields in ([], [{'key': 'encounter', 'type': 'encounter', 'required': False}],
                [{'key': key, 'type': 'encounter', 'required': True} for key in ('one', 'two')]):
            changed = deepcopy(base)
            changed['input_schema'] = {'fields': fields}
            invalid.append(changed)
        for scope in ('bad', [], True):
            changed = deepcopy(base)
            changed['skill_config']['material_plan']['reading_scope'] = scope
            invalid.append(changed)
        changed = deepcopy(base)
        changed['output_schema']['author_shape'] = []
        invalid.append(changed)
        for requirements in ({}, {'writing_0': '内容'}, {'writing_0': '内容', 'writing_1': ' '},
                {'writing_0': '内容', 'writing_1': '内容', 'extra': '不应存在'}):
            changed = deepcopy(base)
            changed['skill_config']['writing_section_requirements'] = requirements
            invalid.append(changed)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                writing.declaration(value, complete=True)

    def test_direct_candidate_without_asset_state_still_freezes_package_declarations(self):
        import json
        candidate = self.candidate()
        uploads, composed = authoring._deep_agent_package_uploads(dict(candidate, draft_id='synthetic-direct'))
        self.assertIsNotNone(composed)
        files = {upload.relative_path: upload.content for upload in uploads}
        manifest = json.loads(files['skill.pkg.json'])
        self.assertEqual(manifest['skill_config'], authoring._draft_skill_config(candidate))
        self.assertEqual(manifest['output_schema']['author_shape'], candidate['skill_spec']['output_schema']['author_shape'])

    def test_partial_markers_are_rejected_before_apply_can_write(self):
        for spec in ({'writing_section_requirements': {}},
                {'material_plan': {'reading_scope': {'mode': 'full_bound_source'}}},
                {'creation_intent': {'kind': 'writing'}}):
            self.assertTrue(sessions.validate_skill_candidate(dict(skill_spec=spec)))
            for owner, kwargs in ((authoring._apply_deep_agent_skill, {}), (authoring._apply_default_skill, {}),
                    (authoring._revise_deep_agent_skill, {'base': {'skill_id': 'never-written'}}),
                    (authoring._revise_preserved_skill, {'base': {'skill_id': 'never-written'}})):
                conn = MagicMock()
                with self.assertRaises(ValueError):
                    owner(conn, draft=dict(skill_spec=spec), user_id='synthetic-author', is_admin=False, **kwargs)
                self.assertEqual(conn.mock_calls, [])

    def test_unconfirmed_or_stale_writing_cannot_compile(self):
        from app.schemas.authoring_form import AuthoringFormInput
        saved = confirmed(writing_form())
        requirements = dict(saved.writing_section_requirements, writing_0='新的内容')
        stale = AuthoringFormInput.model_validate({**saved.model_dump(), 'writing_section_requirements': requirements})
        for form in (writing_form(), stale):
            with self.assertRaisesRegex(ValueError, 'form_shape_unconfirmed'):
                assembler.assemble_form_candidate(form, checks=[], resources=[], bundle_files=[])

    def test_owner_is_shared_with_instance_requirements(self):
        spec = entry.writing_declarations(confirmed(writing_form()))
        version = dict(skill_config={key: spec[key] for key in (*entry.WRITING_FIELDS, 'material_plan') if key in spec},
            output_schema=spec['output_schema'])
        host = writing.RecordWriting.__new__(writing.RecordWriting)
        host.version, host.shape = version, writing.declaration(version)
        with patch.object(writing, 'section_requirements', wraps=writing.section_requirements) as owner:
            self.assertEqual(host.requirements(), spec['writing_section_requirements'])
        owner.assert_called_once()

    def test_legacy_whole_reads_do_not_acquire_new_authoring_requirements(self):
        spec = entry.writing_declarations(confirmed(writing_form()))
        cfg = {key: deepcopy(spec[key]) for key in (*entry.WRITING_FIELDS, 'material_plan') if key in spec}
        cfg.pop('writing_section_requirements')
        cfg['material_plan'].pop('ledger_mode')
        legacy = dict(output_schema=spec['output_schema'], skill_config=cfg)
        self.assertIsNotNone(writing.declaration(legacy))
        with self.assertRaises(ValueError):
            writing.declaration(legacy, complete=True)


if __name__ == '__main__':
    unittest.main()
