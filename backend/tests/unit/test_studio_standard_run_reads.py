from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
import unittest
from unittest.mock import patch

from app.services import object_access_policy as access
from app.services import skill_run_router_service as runs
from app.services import workspace_material_binding as bindings


class StudioReadTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack(); self.addCleanup(self.stack.close)
        self.saved=dict(run_id='trial',skill_id='unpublished',status='success',run_purpose='studio_eval',
                        runner_scope='general',user_id='owner')
        self.sql=[]
        def fetch(conn, query, params=()):
            self.sql.append((query,params))
            if "run_purpose='studio_eval'" in query and 'AND (user_id=%s OR %s)' in query:
                return self.saved if params[1]=='owner' or params[2] else None
            return None
        self.stack.enter_context(patch.object(runs,'fetch_one',side_effect=fetch))
        for name in ('_pinned_chat_read_base','_scheduled_read_base','_batch_trial_base'):
            self.stack.enter_context(patch.object(runs,name,return_value=None))
        self.stack.enter_context(patch.object(runs,'_ensure_general_engine_enabled'))
        self.acl=self.stack.enter_context(patch.object(runs,'check_object_read_access',return_value=None))
        self.stack.enter_context(patch.object(runs,'_load_skill_route_meta',return_value={}))
        self.stack.enter_context(patch.object(runs,'_run_display_metadata',return_value={}))
        self.task=self.stack.enter_context(patch.object(runs,'get_general_task',return_value={
            **self.saved,'output':'原始结果','inputs':{},'output_object':None,'skill_version_snapshot':{'version_label':'未发布草稿'}}))
        self.stack.enter_context(patch('app.services.patient_record_run_access.bound_run_version_status',return_value=None))
        self.stack.enter_context(patch('app.services.skill_result_view_service.result_view_source',return_value='raw'))
        self.stack.enter_context(patch('app.services.check_result_completion.for_saved_run',return_value=None))
        self.status_facts = dict(kind='unknown', state='unknown', has_issues=False,
                                 needs_manual=False, can_claim_clear=False)
        self.status_read = self.stack.enter_context(patch(
            'app.services.saved_run_status.read_authorized_run_status_facts',
            return_value={'trial': self.status_facts},
        ))
        self.stack.enter_context(patch.object(runs,'list_general_run_events',return_value=[]))
        self.stack.enter_context(patch.object(runs,'summarize_general_run_events',return_value={}))
        self.stack.enter_context(patch.object(runs,'read_business_progress',return_value=[]))

    def call(self, kind, user='owner', role='member'):
        fn=getattr(runs,'get_skill_run_'+kind)
        return fn(None,'trial',user_id=user,role=role,department=None,is_department_head=False,
                  **({} if kind=='detail' else dict(after_seq=0)))

    def test_owner_and_admin_can_read_unpublished_trial_without_production_list_change(self):
        for user,role in [('owner','member'),('admin','admin')]:
            with self.subTest(user=user):
                self.status_read.reset_mock()
                detail=self.call('detail',user,role)
                self.assertEqual(detail['analysis_result']['output'],'原始结果')
                self.assertEqual(detail['skill_version_snapshot']['version_label'],'未发布草稿')
                self.assertEqual(detail['result_status_facts'], self.status_facts)
                self.status_read.assert_called_once_with(None, ['trial'])
                self.task.assert_called_with(None,'trial',include_studio=True)
                self.assertEqual(self.call('progress',user,role)['status'],'success')
                if role == 'admin':
                    self.assertEqual(self.call('events',user,role)['items'],[])
                else:
                    with self.assertRaises(runs.SkillRunRouteError) as error:
                        self.call('events',user,role)
                    self.assertEqual(error.exception.status_code,403)
        self.assertTrue(all("runtime_origin='internal' AND external_run_id IS NULL" in q
            for q,p in self.sql if 'AND (user_id=%s OR %s)' in q))

    def test_other_user_gets_404_in_all_read_entries_even_if_object_acl_would_allow(self):
        for kind in ('detail','events','progress'):
            with self.subTest(kind=kind),self.assertRaises(runs.SkillRunRouteError) as error:
                self.call(kind,'other')
            self.assertEqual(error.exception.status_code,404)
        self.acl.assert_not_called()
        self.task.assert_not_called()
        self.status_read.assert_not_called()

    def test_bound_record_revocation_and_technical_event_gate_still_apply(self):
        self.acl.return_value='not_found'
        with self.assertRaises(runs.SkillRunRouteError) as error:
            self.call('detail')
        self.assertEqual(error.exception.status_code,404)
        self.acl.return_value=None
        with self.assertRaises(runs.SkillRunRouteError) as error:
            self.call('events')
        self.assertEqual(error.exception.status_code,403)
        self.status_read.assert_not_called()

    def test_studio_standard_readers_check_frozen_attachment_access(self):
        # The shared ACL reads the persisted run separately. A missing file
        # referenced by its frozen inputs is inaccessible even to an admin.
        saved_run = {**self.saved, 'input_files_json': '[{"file_id":"missing-file"}]'}
        self.acl.side_effect = access.check_object_read_access
        with (
            patch.object(bindings, 'saved_row', return_value=saved_run),
            patch.object(access, '_bound_run_access', return_value=(False, None)),
            patch.object(access, 'fetch_one', return_value=None) as fetch_file,
        ):
            for kind in ('detail', 'progress', 'events'):
                with self.subTest(kind=kind):
                    fetch_file.reset_mock()
                    with self.assertRaises(runs.SkillRunRouteError) as error:
                        self.call(kind, 'admin', 'admin')
                    self.assertEqual(error.exception.status_code, 403)
                    fetch_file.assert_called_once()
                    _, query, params = fetch_file.call_args.args
                    self.assertIn('FROM files', query)
                    self.assertEqual(params, ('missing-file',))
        self.task.assert_not_called()
        self.status_read.assert_not_called()
