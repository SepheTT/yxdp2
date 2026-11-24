"""Narrow UI integration contracts; no live business assets or model calls."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import MagicMock, patch


class RunUiBatch2(unittest.TestCase):
    def test_processing_target_is_applied_before_counts_and_pagination(self):
        from tests.unit.test_capability_library_service import CapabilityLibraryServiceTests, skill, draft_version
        rows = [skill('record', scope='system'), skill('text', scope='system')]
        runtimes = {key: dict(can_run=True, version=dict(draft_version(key), is_published=1,
                    version_label='3', input_schema_json=json.dumps({'fields': [{'key': 'input', 'type': kind}]})))
                    for key, kind in [('record', 'encounter'), ('text', 'textarea')]}
        result, _, _ = CapabilityLibraryServiceTests().call(candidates=rows, runtimes=runtimes,
            processing_target='病历', page_size=1)
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['kind_facets'], {'all': 1, 'skill': 1, 'workflow': 0})
        self.assertEqual([row['skill_id'] for row in result['items']], ['record'])
        self.assertEqual(result['items'][0]['lifecycle']['runnable_version_label'], '3')

    def test_run_config_projects_description_published_state_and_exact_table_entry(self):
        from app.services import skill_run_service as service
        skill = dict(skill_id='single', skill_name='合成技能', skill_scope='general',
                     execution_profile='general_flexible', skill_category='general')
        version = dict(skill_id='single', skill_version_id='sv', version_label='3', is_published=1,
                       clinical_intent='合成说明', authoring_meta_json=json.dumps({'table_batch_entry': {
                           'skill_id': 'wrapper', 'skill_version_id': 'wv', 'editor_url': 'not-for-run-page'}}))
        target = dict(skill=skill, version=version, can_run=True, requested_version_id='sv')
        with patch.object(service, 'resolve_public_run_target', return_value=target), patch.object(service, '_run_page_table_batch_entry', return_value={'skill_id':'wrapper','skill_version_id':'wv'}):
            config = service.get_run_config_v2(MagicMock(), 'single', user_id='u', version_id='sv')
        self.assertEqual(config['description'], '合成说明')
        self.assertTrue(config['selected_version_published'])
        self.assertEqual(config['table_batch_entry'], {'skill_id': 'wrapper', 'skill_version_id': 'wv'})
        self.assertTrue(config['version_pinned'])
        # The table-run-page migration cannot alter an out-of-scope case workspace.
        with patch.object(service, 'resolve_public_run_target', return_value={**target, 'skill':{**skill,'skill_scope':'case'}}), patch.object(service, '_run_page_table_batch_entry') as entry:
            case_config = service.get_run_config_v2(MagicMock(), 'single', user_id='u', version_id='sv')
        entry.assert_not_called()
        self.assertTrue(case_config['can_run'])

    def test_only_old_resolve_route_is_retired(self):
        from app.api.v1.chat import router
        paths = {route.path for route in router.routes}
        self.assertNotIn('/chat/pinned-sessions/resolve', paths)
        self.assertIn('/chat/pinned-sessions/fresh', paths)
        self.assertIn('/chat/pinned-sessions/{session_id}/new', paths)
        from app.api.v1.chat import _handle_pinned_skill_turn
        self.assertTrue(callable(_handle_pinned_skill_turn))

    def test_new_run_picker_and_retirement_dom(self):
        root = Path(__file__).resolve().parents[3] / 'frontend'
        # The normal environment already points at the worktree's read-only dependency link.
        env = dict(os.environ)
        for name in ('RunEntry.batch2.dom.test.tsx', 'UnifiedSkillRunPage.result-surface.test.ts'):
            with self.subTest(script=name):
                result = subprocess.run(['node', '--import', 'tsx', 'src/components/skill-run/' + name],
                    cwd=root, env=env, text=True, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_table_shell_resolution_keeps_exact_child_and_handles_legacy_registration(self):
        from app.services import skill_run_service as service
        single = dict(skill_id='single', skill_version_id='sv', authoring_meta_json='{"table_batch_entry":{"skill_id":"wrapper"}}')
        wrong = dict(skill_version_id='wrong', compiled_dsl_json=json.dumps({'frozen_dependencies':{'skills':{'judge':{'skill_id':'single','skill_version_id':'newer'}}}}))
        exact = dict(skill_version_id='wv', compiled_dsl_json=json.dumps({'frozen_dependencies':{'skills':{'judge':{'skill_id':'single','skill_version_id':'sv'}}}}))
        with patch.object(service, 'fetch_all', return_value=[wrong,exact]), patch('app.services.platform_batch_wrapper.platform_batch_wrapper_child', side_effect=lambda conn, row: ('single', 'newer' if row['skill_version_id']=='wrong' else 'sv')), patch.object(service, 'resolve_public_run_target', return_value={'can_run':True}) as resolve:
            self.assertEqual(service._run_page_table_batch_entry(None,single,user_id='u',is_admin=False),{'skill_id':'wrapper','skill_version_id':'wv'})
            self.assertEqual(resolve.call_args.kwargs['version_id'],'wv')
        with patch.object(service, 'fetch_all', return_value=[exact]), patch('app.services.platform_batch_wrapper.platform_batch_wrapper_child', side_effect=lambda conn, row: ('single', 'newer' if row['skill_version_id']=='wrong' else 'sv')), patch.object(service, 'resolve_public_run_target', return_value={'can_run':False}):
            self.assertIsNone(service._run_page_table_batch_entry(None,single,user_id='u',is_admin=False))


class PublishedVersionDisplayTests(unittest.TestCase):
    def test_numbers_exclude_drafts_include_superseded_versions_and_isolate_skills(self):
        import uuid
        import psycopg
        from psycopg.rows import dict_row
        from app.services.published_version_display import published_version_display_map, published_version_numbers
        sid = 'ordinal-' + uuid.uuid4().hex
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
            try:
                for key in (sid, sid + '-other'):
                    conn.execute('''INSERT INTO skills(skill_id,skill_code,skill_name,skill_category,
                        applicable_review_type,created_at,updated_at) VALUES(%s,%s,%s,'general','general_task','2026-01-01','2026-01-01')''', (key,key,key))
                fixtures = [
                    ('draft', sid, '2026-01-01', 0, None, None),
                    ('old', sid, '2026-01-02', 0, 'first publish', None),
                    ('snapshot', sid, '2026-01-03', 0, None, 'historical-digest'),
                    ('current', sid, '2026-01-04', 1, None, None),
                    ('new-draft', sid, '2026-01-05', 0, None, None),
                    ('other', sid+'-other', '2026-01-01', 1, None, None),
                ]
                for key, skill_id, created, current, note, digest in fixtures:
                    conn.execute('''INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                        created_at,is_published,release_note,snapshot_digest) VALUES(%s,%s,%s,%s,%s,%s,%s)''',
                        (sid+'-'+key,skill_id,'package-'+key,created,current,note,digest))
                expected = {sid+'-old':1,sid+'-snapshot':2,sid+'-current':3,sid+'-other':1}
                self.assertEqual(published_version_numbers(conn,[sid,sid+'-other']),expected)
                dates = {sid+'-'+key: created for key, _, created, *_ in fixtures}
                self.assertEqual(published_version_display_map(conn,[sid,sid+'-other']), {
                    version_id: {'version_number': number, 'created_at': dates[version_id]}
                    for version_id, number in expected.items()
                })
                self.assertEqual(published_version_display_map(conn,[]), {})
                # Rollback changes the current pointer, never the version's ordinal.
                conn.execute('UPDATE skill_versions SET is_published=0,release_note=%s WHERE skill_version_id=%s',('published',sid+'-current'))
                conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',(sid+'-old',))
                self.assertEqual(published_version_numbers(conn,[sid,sid+'-other']),expected)
                self.assertEqual(published_version_numbers(conn,[]),{})
            finally:
                conn.rollback()

    def test_config_library_and_record_choices_project_the_selected_version_number(self):
        from app.services import skill_run_service as service
        from tests.unit.test_capability_library_service import CapabilityLibraryServiceTests, skill, draft_version
        version = dict(draft_version('s'),skill_version_id='sv',is_published=1,version_label='package-technical',
                       input_schema_json='{"fields":[{"key":"record","type":"encounter"}]}')
        target = dict(skill=skill('s',scope='system'),version=version,can_run=True)
        with patch('app.services.published_version_display.published_version_numbers',return_value={'sv':3}):
            with patch.object(service,'resolve_public_run_target',return_value=target):
                config = service.get_run_config_v2(MagicMock(),'s',user_id='u')
            self.assertEqual(config['selected_version_number'],3)
            result,_,_=CapabilityLibraryServiceTests().call(candidates=[target['skill']],runtimes={'s':target},version_numbers={'sv':3})
            from app.schemas.capability_library import CapabilityLibraryItem
            item = CapabilityLibraryItem.model_validate(result['items'][0]).model_dump()
            self.assertEqual(item['lifecycle']['runnable_version_number'],3)
            self.assertEqual(item['lifecycle']['runnable_version_label'],'package-technical')
            from app.api.v1 import skills as api
            from app.schemas.auth import CurrentUser
            with patch.object(api,'list_skills',return_value=[target['skill']]), patch.object(api,'fetch_all',return_value=[version]), patch.object(service,'resolve_public_run_target',return_value=target), patch('app.services.launch_contract_service.validate_encounter_launch_contract'):
                response=api.get_skills(conn=MagicMock(),current_user=CurrentUser(user_id='u',role='member',display_name='合成成员',auth_method='test'),encounter_input=True,lifecycle_state=None)
            self.assertEqual(response['data'][0]['runnable_version_number'],3)
            self.assertEqual(response['data'][0]['runnable_version_id'],'sv')
