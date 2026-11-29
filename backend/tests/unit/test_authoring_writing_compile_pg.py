"""Synthetic PG/Redis writing candidate, package, version and reopen round-trip."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import loads_json
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_assist_service as assist
from app.services import authoring_form_service as forms
from app.services import general_authoring_session_service as sessions
from app.services.material_blocks.record_writing import declaration
from tests.unit.test_authoring_entry_writing import writing_form
from tests.unit.test_authoring_entry_writing_pg import create_workflow_writing_child
from tests.unit import test_authoring_form_compile_pg as fixture


class WritingCompilePGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row

    def create(self, titles, domain, *, priorities=None):
        raw = writing_form(titles).model_dump()
        raw.update(purpose=domain, input='')  # Source binding is fixed; extra focus text is optional.
        if priorities is not None:
            raw['writing_section_source_priorities'] = priorities
        with self.connection() as conn:
            draft = create_workflow_writing_child(conn, raw, user_id=self.user, is_admin=True)
            return assist.confirm_form_shape(conn, form_draft_id=draft['form_draft_id'],
                expected_revision=draft['revision'], shape=draft['form']['author_shape'],
                user_id=self.user, is_admin=True)

    def assert_saved(self, draft, prepared, result):
        self.assertFalse(prepared['issues'], prepared['issues'])
        row = self.row(result)
        spec = prepared['candidate']['skill_spec']
        cfg = loads_json(row['skill_config_json'], {})
        shape = loads_json(row['output_schema_json'], {})['author_shape']
        self.assertIsNotNone(declaration(dict(row), complete=True))
        self.assertEqual(cfg['creation_intent'], {'kind': 'writing'})
        self.assertEqual(cfg['writing_section_requirements'], draft['form']['writing_section_requirements'])
        self.assertEqual(shape, draft['form']['author_shape'])
        manifest = json.loads((Path(row['bundle_root_path']) / 'skill.pkg.json').read_text())
        self.assertEqual(manifest['skill_config'], cfg)
        self.assertEqual(manifest['material_plan'], cfg['material_plan'])
        self.assertEqual(manifest['output_schema']['author_shape'], shape)
        self.assertEqual(manifest['input_schema'], loads_json(row['input_schema_json'], {}))
        with self.connection() as conn:
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
            baseline = sessions.project_baseline_snapshot(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                user_id=self.user, is_admin=True)
        for key in ('creation_intent', 'writing_section_requirements', 'author_shape'):
            self.assertEqual(reopened['form'][key], draft['form'][key])
        projected = baseline['snapshot']
        self.assertEqual(sessions.validate_skill_candidate(projected, inherited_bundle=True), [])
        for key in ('creation_intent', 'record_reading_contract', 'writing_section_requirements', 'material_plan'):
            self.assertEqual(projected['skill_spec'][key], cfg[key])
        self.assertEqual(projected['skill_spec']['output_schema']['author_shape'], shape)
        self.assertEqual(row['logic_notes'], spec['system_prompt'])
        return reopened

    def test_writing_priority_persists_in_generated_version_and_reopens(self):
        from app.services.general_task_service import build_skill_version_snapshot

        field = 'writing_section_source_priorities'
        priorities = {'writing_0': ['LABORATORY_REPORT', 'COURSE_RECORD']}
        draft = self.create(('检验经过', '未决事项'), '整理检验经过', priorities=priorities)
        with patch.object(fixture.compile, 'shape_gate_errors', fixture.REAL_SHAPE_GATE):
            prepared = self.prepare(draft)
            self.assertFalse(prepared['issues'], prepared)
            result = self.generate(draft, prepared)
        reopened = self.assert_saved(draft, prepared, result)
        self.assertEqual(reopened['form'][field], priorities)
        row = self.row(result)
        self.assertEqual(loads_json(row['skill_config_json'], {})[field], priorities)
        self.assertEqual(build_skill_version_snapshot(row)['_material_plan_snapshot'][field], priorities)
        self.model.call_structured_exact.assert_not_called()

    def test_two_shapes_three_domains_compile_apply_package_reopen_and_revise(self):
        cases = ((('用药经过', '未决事项'), '用药经过'),
            (('事项说明', '处理经过', '仍待说明'), '收费事项说明'),
            (('检查检验经过', '未决事项'), '检查检验经过'))
        for titles, domain in cases:
            with self.subTest(domain=domain):
                draft = self.create(titles, domain)
                prepared = self.prepare(draft)
                self.assertFalse(prepared['issues'], prepared['issues'])
                result = self.generate(draft, prepared)
                self.assertEqual(self.generate(draft, prepared), result)
                reopened = self.assert_saved(draft, prepared, result)
                edited = deepcopy(reopened['form'])
                edited['author_shape']['sections'].reverse()
                edited['author_shape']['sections'][0]['title'] += '（改稿）'
                with self.connection() as conn:
                    changed = forms.update_form(conn, form_draft_id=reopened['form_draft_id'],
                        expected_revision=reopened['revision'], form=AuthoringFormInput.model_validate(edited),
                        user_id=self.user, is_admin=True)
                    self.assertNotIn('author_shape_confirmation', changed['form'])
                    changed = assist.confirm_form_shape(conn, form_draft_id=changed['form_draft_id'],
                        expected_revision=changed['revision'], shape=changed['form']['author_shape'],
                        user_id=self.user, is_admin=True)
                revised_prepare = self.prepare(changed)
                revised = self.generate(changed, revised_prepare)
                self.assertNotEqual(revised['version_id'], result['version_id'])
                self.assertEqual(revised['skill_id'], result['skill_id'])
                self.assert_saved(changed, revised_prepare, revised)
        self.model.call_structured_exact.assert_not_called()


if __name__ == '__main__':
    unittest.main()
