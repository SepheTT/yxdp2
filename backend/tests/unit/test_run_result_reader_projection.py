import json
import unittest
from unittest.mock import MagicMock, patch

from app.services import packet_v2_progress, patient_record_report_presentation as presentation
from app.services import runtime_limit_visibility as limits
from app.services import skill_run_router_service as runs
from app.services.author_result_edits import result_hash
from app.services.result_item_review_service import enumerate_items
from app.services.skill_result_view_service import member_result_view


class RunResultReaders(unittest.TestCase):
    def test_run_list_prepares_record_acl_once_per_alias(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = []  # No workspace material candidates.

        def read_rows(conn, sql, params):
            if ' AS skill_name ' in sql and 'SELECT DISTINCT' in sql:
                return [{'skill_id': 's', 'skill_name': '合成能力'}]
            if 'SELECT DISTINCT' in sql:
                return [{'c': '有问题'}]
            return []

        with patch('app.services.patient_record_run_access.bound_run_read_where',
                   return_value=('TRUE', [])) as acl, \
             patch.object(runs, 'fetch_one', return_value={'total': 0}), \
             patch.object(runs, 'fetch_all', side_effect=read_rows):
            result = runs.list_skill_runs(conn, user_id='u', role='member', department=None,
                is_department_head=False, keyword='synthetic', skill_id='s')
        conn.execute.assert_called_once()
        self.assertIn('_workspace_material_binding', conn.execute.call_args.args[1])
        self.assertEqual(result, dict(items=[], total=0, page=1, page_size=20,
            skills=[{'skill_id': 's', 'skill_name': '合成能力'}], conclusions=['category:issue']))
        self.assertEqual([c.kwargs.get('run_alias', 'gr') for c in acl.call_args_list], ['gr', 'child'])

    def test_record_presentation_filters_identity_and_preserves_review_digest(self):
        text = '💊甲/乙，分级为Ⅰ类。'
        issue = dict(problem=text, trigger='', reasoning='', recommendation='', fact_ids=['demographics'],
                     basis_refs=[], record_evidence_status='verified', unreferenced_mentions=[
                         {'field': 'problem', 'start': 3, 'end': 4}, {'field': 'problem', 'start': 8, 'end': 10}])
        report = dict(encounter_ref={'version_id': 'v'}, issues=[issue], facts=[
            dict(fact_id='demographics', assertion='姓名：示例 性别：女 年龄：40岁 病案号：X123',
                 record_evidence_status='verified', record_refs=[dict(quality={'internal': True}, excerpt='身份表头')]),
            dict(fact_id='clinical', assertion='年龄：40岁，记录描述胸痛',
                 record_evidence_status='verified', record_refs=[dict(quality={'internal': True}, excerpt='已有原文')])])
        digest = result_hash(report)
        view = presentation.report_view(report)
        self.assertEqual([fact['fact_id'] for fact in view['facts']], ['clinical'])
        self.assertNotIn('quality', view['facts'][0]['record_refs'][0])
        self.assertIn('甲/乙【未核实】', view['issues'][0]['problem'])
        self.assertEqual(enumerate_items(report)[0]['report_hash'], digest)
        self.assertEqual(enumerate_items(report)[0]['title'], view['issues'][0]['problem'])
        self.assertEqual(result_hash(report), digest)

    def test_member_serialized_detail_omits_audit_copy_and_private_fields(self):
        identity = dict(fact_id='identity', assertion='姓名：合成甲', record_refs=[],
                        record_evidence_status='verified')
        report = dict(encounter_ref={'version_id': 'v'}, issues=[], facts=[identity],
                      ledger=[], audit_blob={'secret': 'synthetic-audit'})
        detail = dict(run_id='r', status='success', output_object=report,
                      trace={'patient_record_report': {'facts': [identity]}})
        facts = dict(kind='check', state='unknown', has_issues=False, needs_manual=False, can_claim_clear=False)
        from contextlib import ExitStack
        with ExitStack() as stack:
            for name, value in {'fetch_one': {'run_id': 'r'}, '_run_reader_error': None,
                                '_ensure_general_engine_enabled': None, 'get_general_task': detail,
                                '_load_skill_route_meta': {}, '_run_display_metadata': {}}.items():
                stack.enter_context(patch.object(runs, name, return_value=value))
            stack.enter_context(patch.object(presentation, 'record_identity', return_value={'label': '病历'}))
            stack.enter_context(patch('app.services.patient_record_run_access.bound_run_version_status', return_value=None))
            stack.enter_context(patch('app.services.patient_record_access.saved_writing_excerpt_reader', return_value=None))
            stack.enter_context(patch('app.services.saved_run_status.read_authorized_run_status_facts',
                                      return_value={'r': facts}))
            result = runs.get_skill_run_detail(None, 'r', user_id='m', role='member', department=None,
                                               is_department_head=False)
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn('合成甲', encoded)
        self.assertNotIn('synthetic-audit', encoded)
        self.assertNotIn('patient_record_report', result['analysis_result'])
        self.assertEqual(result['analysis_result']['output_object']['facts'], [])
        self.assertEqual(result['result_status_facts'], facts)

    def test_identity_boundary_and_history_keep_clinical_prose(self):
        from app.services.skill_result_view_service import author_view
        self.assertFalse(presentation.identity_only({'assertion': '年龄：70岁伴肾功能下降'}))
        self.assertTrue(presentation.identity_only({'assertion': '年龄：70 岁'}))
        saved = dict(shape=dict(kind='sections', show='all', sections=[
            dict(key='identity', title='基本信息', cited=True), dict(key='mixed', title='临床', cited=True)]),
            sections={'identity': '姓名：合成甲', 'mixed': '年龄：70岁伴肾功能下降'},
            sources={'identity': ['F1'], 'mixed': ['R2']},
            refs={'F1': dict(source_kind='record_fact', quote='姓名：合成甲', refs=['R1']),
                  'R1': dict(source_kind='record', quote='姓名：合成甲'),
                  'R2': dict(source_kind='record', quote='年龄：70岁伴肾功能下降')})
        view = author_view(saved)
        self.assertNotIn('合成甲', json.dumps(view, ensure_ascii=False))
        self.assertEqual(view['sections'][1]['text'], '年龄：70岁伴肾功能下降')
        self.assertEqual(view['sections'][1]['sources'], ['R2'])

    def test_identity_clipping_keeps_shared_evidence_for_visible_clinical_facts(self):
        from app.services.skill_result_view_service import author_view
        clinical = '70岁伴肾功能下降'
        saved = dict(shape=dict(kind='sections', show='all', sections=[
            dict(key='identity', title='基本信息', cited=True),
            dict(key='clinical', title='临床', cited=True)]),
            sections={'identity': '年龄：70岁', 'clinical': clinical},
            sources={'identity': ['F1'], 'clinical': ['F2', 'R1']},
            refs={'F1': dict(source_kind='record_fact', quote='年龄：70岁', refs=['R1', 'R2']),
                  'F2': dict(source_kind='record_fact', quote=clinical, refs=['R1']),
                  'R1': dict(source_kind='record', quote='年龄：70岁'),
                  'R2': dict(source_kind='record', quote='年龄：70岁')})
        view = author_view(saved)
        self.assertEqual(view['sections'][0]['sources'], [])
        self.assertEqual(view['sections'][1]['text'], clinical)
        self.assertEqual(view['sections'][1]['sources'], ['F2', 'R1'])
        self.assertEqual(view['refs']['F2']['refs'], ['R1'])
        self.assertEqual(view['refs']['R1']['quote'], '年龄：70岁')
        self.assertEqual(set(view['refs']), {'F2', 'R1'})

    def test_cancelled_packets_distinguish_unsent_stopped_and_returned(self):
        row = dict(status='cancelled', skill_version_snapshot_json=json.dumps({
            'packet_execution': {'mode': 'per_check_packet/v2'}}))
        def stages(*attempts):
            packets = [dict(status='failed', attempt=int(attempt is not None),
                            attempts_json=json.dumps([attempt] if attempt is not None else []))
                       for attempt in attempts]
            return {s['code']: s['state'] for s in packet_v2_progress.project(row, packets=packets)['stages']}
        self.assertEqual(stages(None)['judgement'], 'pending')
        sent = {'logical_calls': 2, 'packet_responses': [{'round': 0}]}
        self.assertEqual(stages(sent, None)['judgement'], 'stopped')
        self.assertEqual(stages(sent)['followup'], 'stopped')
        returned = {**sent, 'packet_responses': [{'round': 0}, {'round': 1}]}
        self.assertEqual(stages(returned)['followup'], 'completed')

    def test_short_quote_and_six_review_hits_do_not_become_seven_coverage_warnings(self):
        body = '示' * 612 + '尾'
        report = dict(facts=[dict(fact_id='f', assertion=body, record_evidence_status='verified',
                    record_refs=[dict(source_ref='r', excerpt=body, returned=True, citation_eligible=True)])], issues=[])
        from app.services.author_result_service import materials
        mats, refs = materials(dict(output_object=report))
        self.assertIn('尾', mats['objects'][0])
        self.assertEqual(len(refs.sources['R1']['quote']), 600)
        prefix = limits.hit('read_window_cap', phase='organize', effect='incomplete',
            limit_key='author_material.prefix_chars', unfinished=[
                dict(kind='unorganized', scope_ref={'ref_id': 'R1'}, expected=613, delivered=600)])
        review = [limits.hit('result_projection_cap', limit_key='consistency_review.quote_chars',
                   unfinished=[dict(scope_ref={'quote_index': n})]) for n in range(6)]
        value = limits.build_visibility(report=report, trace={'limit_hits': [prefix, *review]},
                                        author={'shape': True}, status='success')
        self.assertEqual(len(value['hits']), 7)
        self.assertEqual(len(value['info_messages']), 1)
        self.assertIn('一致性复核', value['message'])
        self.assertNotIn('另有', value['message'])
        self.assertIsNone(value['organization_completion'])
        business = member_result_view({'runtime_limits': value, 'trace': {'diagnostic': True}})
        self.assertNotIn('hits', business['runtime_limits'])
        self.assertNotIn('trace', business)
        failed = limits.build_visibility(report=report, trace={'limit_hits': [prefix]},
                                         author={'shape': True, 'organized': False})
        self.assertEqual(failed['organization_completion'], 'incomplete')
        self.assertNotIn('info_messages', failed)

    def test_cancelled_packet_keeps_saved_result_without_inventing_completed_stages(self):
        row = dict(status='cancelled',
                   skill_version_snapshot_json=json.dumps({'packet_execution': {'mode': 'per_check_packet/v2'}}),
                   output_object_json=json.dumps({'execution_mode': 'per_check_packet/v2',
                       'completion': {'status': 'partial'}}))
        value = packet_v2_progress.project(row)
        self.assertEqual(value['stage'], 'stopped')
        self.assertTrue(value['result_saved'])
        self.assertTrue(all(stage['state'] != 'completed' for stage in value['stages']))

    def test_admin_only_filters_before_enum_validation(self):
        for query in ({'limit_code': ''}, {'limit_code': 'invalid'}, {'archived': True}):
            with self.assertRaises(runs.SkillRunRouteError) as caught:
                runs._run_list_where(None, user_id='member', role='member', department=None, **query)
            self.assertEqual(caught.exception.status_code, 403)

    def test_archive_rejects_runs_outside_the_terminal_formal_scope(self):
        base = dict(run_purpose='production_review', status='success', parent_run_id=None,
                    runtime_origin='internal', external_run_id=None, archived_at=None,
                    local_can_archive=False, external_candidate=False)
        for changes in ({'status': 'running'}, {'parent_run_id': 'parent'}, {'runtime_origin': 'external'},
                        {'external_run_id': 'outside'}, {'run_purpose': 'chat_tool'}):
            with self.subTest(changes=changes), patch.object(runs, 'check_object_read_access', return_value=None), \
                    patch.object(runs, 'fetch_one', return_value={**base, **changes}) as fetch:
                conn = MagicMock()
                with self.assertRaises(runs.SkillRunRouteError) as caught:
                    runs.set_run_archived(conn, 'run', archived=True, user_id='admin', role='admin')
                self.assertEqual(caught.exception.status_code, 409)
                self.assertIn('FOR UPDATE OF gr', fetch.call_args.args[1])
                fetch.assert_called_once()
                conn.commit.assert_not_called()

    def test_studio_history_filters_before_total_and_uses_exact_version(self):
        rows = [
            {'run_id': 'unreadable', 'user_id': 'a', 'run_purpose': 'studio_eval'},
            {'run_id': 'visible', 'user_id': 'a', 'run_purpose': 'studio_eval'},
        ]
        with patch.object(runs, 'fetch_all', return_value=rows) as fetch, patch.object(
                runs, 'check_object_read_access', side_effect=['access_denied', None]):
            visible = runs.studio_history_rows(None, skill_id='skill', version_id='exact',
                                               user_id='a', role='member')
        self.assertEqual(visible, rows[1:])
        self.assertIn('AND (user_id=%s OR %s)', fetch.call_args.args[1])
        self.assertEqual(fetch.call_args.args[2], (False, 'skill', 'exact', 'a', False, False))

    def test_archive_accepts_completed_fixed_skill_chat(self):
        row = dict(run_purpose='pinned_skill_chat', status='success', parent_run_id=None,
                   runtime_origin='internal', external_run_id=None, archived_at=None,
                   local_can_archive=True)
        with patch.object(runs, 'check_object_read_access', return_value=None), \
                patch.object(runs, 'fetch_one', return_value=row):
            conn = MagicMock()
            self.assertEqual(runs.set_run_archived(
                conn, 'run', archived=False, user_id='admin', role='admin'),
                dict(run_id='run', archived_at=None))
            conn.commit.assert_called_once()

    def test_studio_history_can_select_archived_for_admin(self):
        with patch.object(runs, 'fetch_all', return_value=[]) as fetch:
            self.assertEqual(runs.studio_history_rows(
                None, skill_id='skill', version_id='exact', user_id='admin', role='admin', archived=True), [])
        self.assertIn('archived_at', fetch.call_args.args[1])
