"""Pure checks for the unified report list/detail queries; no database."""
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import medcase_report_service as service


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


class ReportListTests(unittest.TestCase):
    def test_non_admin_only_sees_own_reports(self):
        rows = [{"id": "r1", "report_kind": "summary", "created_at": None}]
        with patch.object(service, "fetch_one", return_value={"n": 1}), \
                patch.object(service, "fetch_all", return_value=rows) as query:
            result = service.list_reports(None, user(), {}, page=1, page_size=10)
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("r.created_by = %s", sql)
        self.assertEqual(params, ("u1", 10, 0))
        self.assertEqual(result["total"], 1)

    def test_exact_medcase_filter_uses_resolved_primary_key_for_both_queries(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}) as count, \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(None, user(), {"medcase_id": " case-12 "}, page=1, page_size=20)
        for call in (count.call_args, query.call_args):
            self.assertIn("AND mi.id = %s", call.args[1])
            self.assertIn("WHERE id = r.mcid OR", call.args[1])
            self.assertNotIn("ILIKE", call.args[1])
            self.assertEqual(call.args[2][:2], ("u1", "case-12"))
        self.assertIn("FROM mda_medcase_result r", query.call_args.args[1])

    def test_admin_sees_all_until_mine_is_checked(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(None, user("boss", "admin"), {}, page=1, page_size=10)
            self.assertEqual(query.call_args.args[2], (10, 0))
            service.list_reports(None, user("boss", "admin"), {"mine": True}, page=1, page_size=10)
            self.assertEqual(query.call_args.args[2], ("boss", 10, 0))

    def test_filters_and_unknown_sort_bind_safely(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(
                None, user(), {"mcid": " 12 ", "title": " 报告 ", "agent_name": " 审核 ", "job_id": " j1 ",
                               "created_from": "2026-01-01", "created_to": "2026-01-02"},
                page=3, page_size=20, order_by="id; DROP TABLE mda_medcase_result", order_dir="asc")
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("ORDER BY t.created_at ASC", sql)
        self.assertEqual(params, ("u1", "%12%", "%12%", "%报告%", "%审核%", "j1",
                                  "2026-01-01", "2026-01-02", 20, 40))

    def test_both_report_kinds_come_from_the_report_table_only(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(None, user(), {}, page=1, page_size=10)
        sql = query.call_args.args[1]
        self.assertIn("FROM mda_medcase_result r", sql)
        self.assertIn("r.report_kind", sql)
        self.assertIn("r.remark", sql)
        for other in ("general_runs", "batch_job_items", "batch_jobs", "UNION"):
            self.assertNotIn(other, sql)

    def test_remark_is_searched_like_other_text_columns(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(None, user(), {"remark": " 重点 "}, page=1, page_size=10)
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("t.remark ILIKE %s", sql)
        self.assertEqual(params, ("u1", "%重点%", 10, 0))


    def test_creator_display_name_is_joined_and_sortable(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_reports(None, user(), {}, page=1, page_size=10, order_by="created_by_name")
        sql = query.call_args.args[1]
        self.assertIn("LEFT JOIN users cu ON cu.user_id = r.created_by", sql)
        self.assertIn("AS created_by_name", sql)
        self.assertIn("ORDER BY t.created_by_name DESC", sql)


class ReportDetailTests(unittest.TestCase):
    def test_other_users_report_is_reported_as_missing(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "other"}):
            with self.assertRaises(HTTPException) as denied:
                service.get_report(None, user("u1"), "r1", "summary")
        self.assertEqual(denied.exception.status_code, 404)

    def test_admin_reads_any_report(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "other"}):
            self.assertEqual(service.get_report(None, user("boss", "admin"), "r1")["id"], "r1")

    def test_kind_filter_is_pushed_into_the_query(self):
        with patch.object(service, "fetch_one", return_value={"id": "i1", "content": "结论",
                                                             "created_by": "u1"}) as query:
            result = service.get_report(None, user(), "i1", "item")
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("r.report_kind = %s", sql)
        self.assertIn("r.content", sql)
        self.assertEqual(params, ("i1", "item"))
        self.assertEqual(result["content"], "结论")

    def test_unknown_kind_reads_by_id_only(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "u1"}) as query:
            service.get_report(None, user(), "r1", "bogus")
        self.assertNotIn("r.report_kind = %s", query.call_args.args[1])
        self.assertEqual(query.call_args.args[2], ("r1",))

    def test_missing_report_is_404(self):
        with patch.object(service, "fetch_one", return_value=None):
            with self.assertRaises(HTTPException) as missing:
                service.get_report(None, user("boss", "admin"), "nope")
        self.assertEqual(missing.exception.status_code, 404)

    def test_shaped_failed_arrangement_is_projected_as_the_author_format(self):
        import json
        row = dict(id="run", report_kind="item", created_by="u1",
                   content="病历分析报告\n\n患者信息：合成患者甲\n\n已核实原文事实", sources_json={})
        run = dict(user_id="u1", agent_trace_json="{}", author_result_json=json.dumps(dict(
            shape=dict(kind="sections", sections=[dict(key="s1", title="一、基本"),
                                                  dict(key="s2", title="二、结论")]),
            organized=False, state="manual_required", reasons=["没能整理"])),
            skill_version_snapshot_json=None)
        with patch.object(service, "fetch_one", side_effect=[row, run]), \
                patch("app.services.run_report_service.report_text_and_sources") as load:
            result = service.get_report(None, user(), "run", "item")
        self.assertTrue(result["content"].startswith("患者信息：合成患者甲"))
        self.assertIn("## 一、基本", result["content"])
        self.assertIn("## 二、结论", result["content"])
        self.assertIn("智能体执行异常", result["content"])
        self.assertNotIn("病历分析报告", result["content"])
        self.assertNotIn("已核实原文事实", result["content"])
        self.assertEqual(result["sources_json"], {})
        load.assert_not_called()

    def test_arranged_shaped_body_is_not_rewritten(self):
        import json
        row = dict(id="run", report_kind="item", created_by="u1",
                   content="患者信息：合成患者甲\n\n## 一、基本\n正文", sources_json={})
        run = dict(user_id="u1", agent_trace_json="{}", author_result_json=json.dumps(dict(
            shape=dict(kind="sections", sections=[dict(key="s1", title="一、基本")]), organized=True)),
            skill_version_snapshot_json=None)
        with patch.object(service, "fetch_one", side_effect=[row, run]), \
                patch("app.services.run_report_service.report_text_and_sources", return_value=("", {})):
            result = service.get_report(None, user(), "run", "item")
        self.assertEqual(result["content"], row["content"])


class SavedReportSourcesTests(unittest.TestCase):
    def setUp(self):
        # 这组只验附录投影；读者权限关口另由 test_hospital_report_reader_checks 覆盖。
        access = patch('app.services.hospital_report_access.can_read_all', return_value=True)
        access.start()
        self.addCleanup(access.stop)

    def read(self, row, candidates):
        from copy import deepcopy
        original = deepcopy(row)
        with patch.object(service, 'fetch_one', side_effect=[row, {'user_id': 'u1'}]), \
             patch('app.services.run_report_service.report_text_and_sources', return_value=('不用的新正文', candidates)), \
             patch.object(service, 'execute') as write:
            result = service.get_report(None, user(), 'run', 'item')
        write.assert_not_called()
        self.assertEqual(row, original)
        return result

    def test_auto_delivered_noise_is_removed_without_renumbering_adopted_sources(self):
        import json
        row = dict(id='run', report_kind='item', created_by='u1',
            content='正文 [S1]\n\n## 参考依据（本次交付的指南片段）\n本次检查已交付以下指南片段，供核对判定依据：\n[S8] [S13]\n\n## 引用原文\n[S1] 病历事实\n事实\n\n[S8] 依据\n保留依据\n\n[S13] 依据\n编写组长 合成作者\n',
            reviewed_content='人工定稿', sources_json={
                'S1': dict(source_kind='record_fact'),
                'S8': dict(source_kind='kb', source_ref='adopted'),
                'S13': dict(source_kind='kb', source_ref='noise')})
        run = dict(user_id='u1', agent_trace_json=json.dumps(dict(delivered_basis=[
            dict(source_ref='adopted'), dict(source_ref='noise')])))
        with patch.object(service, 'fetch_one', side_effect=[row, run]), \
             patch('app.services.run_report_service.report_text_and_sources', return_value=('', {
                 'S2': dict(source_kind='kb', source_ref='adopted', quote='保留依据')})):
            result = service.get_report(None, user(), 'run', 'item')
        self.assertNotIn('S13', result['content'])
        self.assertNotIn('编写组长', result['content'])
        self.assertIn('[S8]', result['content'])
        self.assertEqual(list(result['sources_json']), ['S1', 'S8'])
        self.assertEqual(result['reviewed_content'], row['reviewed_content'])
        self.assertIn('S13', row['content'])

    def test_automatic_cleanup_keeps_reviewed_or_body_citations_and_requires_delivery_proof(self):
        for text, reviewed, delivered in (
            ('正文 [S13]', '', True), ('正文', '人工定稿 [S13]', True), ('正文', '', False)):
            source = dict(source_kind='kb', source_ref='noise')
            row = dict(content=text + '\n\n## 参考依据（本次交付的指南片段）\n'
                '本次检查已交付以下指南片段，供核对判定依据：\n[S13]\n\n## 引用原文\n[S13] 依据\n保留原文',
                reviewed_content=reviewed, sources_json={'S13': source})
            trace = dict(delivered_basis=[dict(source_ref='noise')] if delivered else [])
            projected, sources = service._without_forced_delivery_sources(row, row['sources_json'], {}, trace)
            self.assertEqual(projected, row)
            self.assertEqual(sources, row['sources_json'])

    def test_complete_unadopted_delivery_does_not_claim_original_was_lost(self):
        import json
        row = dict(id='run', report_kind='item', created_by='u1', content='原文', sources_json={})
        run = dict(user_id='u1', agent_trace_json=json.dumps(dict(
            delivered_basis=[dict(source_ref='unused', quote='完整交付')],
            steps=[dict(step='material_tool_return', tool='search_skill_kb', model_visible_count=1)])))
        with patch.object(service, 'fetch_one', side_effect=[row, run]), \
             patch('app.services.run_report_service.report_text_and_sources', return_value=('', {})):
            self.assertEqual(service.get_report(None, user(), 'run', 'item'), row)

    def test_missing_kb_is_appended_without_replacing_saved_or_reviewed_text(self):
        row = dict(id='run', report_kind='item', created_by='u1', status=1,
                   content='保存的正文 [S1]', reviewed_content='药师定稿 [S7]',
                   sources_json={'S1': {'source_kind': 'record', 'quote': '病历'}})
        kb = dict(source_kind='kb', source_ref='kb-ref', document_name='合成规范.pdf', page_no=3,
                  quote='规范原文', basis_status='unverified')
        result = self.read(row, {'S2': kb, 'S3': kb})
        self.assertTrue(result['content'].startswith(row['content']))
        self.assertIn('本次查阅资料', result['content'])
        self.assertIn('未通过依据核对', result['content'])
        self.assertIn('[S8]', result['content'])
        self.assertEqual(result['reviewed_content'], row['reviewed_content'])
        self.assertEqual(result['status'], 1)
        self.assertEqual(result['sources_json']['S1'], row['sources_json']['S1'])
        self.assertEqual(list(result['sources_json']), ['S1', 'S8'])

    def test_existing_citation_appendix_stays_single_and_keeps_all_entries(self):
        row = dict(id='run', report_kind='item', created_by='u1',
            content='原报告正文 [S1]\n\n## 引用原文\n[S1] 病历原文\n旧片段',
            reviewed_content='定稿', sources_json={'S1': {'source_kind': 'record', 'quote': '旧片段'}})
        result = self.read(row, {'S2': dict(source_kind='kb', source_ref='new', quote='# 规范原文')})
        body, appendix = result['content'].split('## 引用原文')
        self.assertTrue(body.startswith('原报告正文 [S1]'))
        self.assertIn('本次查阅资料', body)
        self.assertIn('[S1] 病历原文\n旧片段', appendix)
        self.assertIn('[S2] 查阅资料', appendix)
        self.assertIn('//# 规范原文', appendix)
        self.assertEqual(result['reviewed_content'], '定稿')

    def test_existing_kb_is_not_duplicated_or_renumbered(self):
        kb = dict(source_kind='kb', source_ref='kb-ref', quote='规范原文')
        row = dict(id='run', report_kind='item', created_by='u1', content='原文 [S6]',
                   sources_json={'S6': kb})
        self.assertEqual(self.read(row, {'S2': kb}), row)

    def test_missing_or_inaccessible_run_keeps_snapshot_without_loading_sources(self):
        row = dict(id='run', report_kind='item', created_by='u1', content='原文', sources_json={})
        for run in (None, {'user_id': 'other'}):
            with self.subTest(run=run), patch.object(service, 'fetch_one', side_effect=[row, run]), \
                 patch('app.services.run_report_service.report_text_and_sources') as load, \
                 patch.object(service, 'execute') as write:
                self.assertEqual(service.get_report(None, user(), 'run'), row)
                load.assert_not_called()
                write.assert_not_called()

    def test_summary_report_never_uses_same_id_run_sources(self):
        row = dict(id='summary', report_kind='summary', created_by='u1', content='综合报告')
        with patch.object(service, 'fetch_one', return_value=row) as read, \
             patch('app.services.run_report_service.report_text_and_sources') as load:
            self.assertEqual(service.get_report(None, user(), 'summary'), row)
            self.assertEqual(read.call_count, 1)
            load.assert_not_called()

    def test_projection_is_idempotent_for_all_object_domains(self):
        for domain in ('用药', '医保收费', '检查检验'):
            with self.subTest(domain=domain):
                row = dict(id='run', report_kind='item', created_by='u1', content='原文', sources_json={})
                candidates = {'S1': dict(source_kind='kb', source_ref='ref', quote='合成原文',
                    document_name=domain+'规范.pdf', basis_status='verified')}
                projected = self.read(row, candidates)
                self.assertIn('依据已核对', projected['content'])
                self.assertEqual(self.read(projected, candidates), projected)

    def test_no_recoverable_source_leaves_saved_snapshot_unchanged(self):
        row = dict(id='run', report_kind='item', created_by='u1', content='原文', sources_json={})
        self.assertEqual(self.read(row, {}), row)

    def test_delivered_metadata_without_original_reports_gap_without_fabricating_sources(self):
        import json
        row = dict(id='run', report_kind='item', created_by='u1', content='正文\n\n## 引用原文\n旧引用',
                   reviewed_content='人工定稿', sources_json={})
        run = dict(user_id='u1', agent_trace_json=json.dumps(dict(steps=[dict(
            step='material_tool_return', tool='search_skill_kb', model_visible_count=2)])))
        with patch.object(service, 'fetch_one', side_effect=[row, run]), \
             patch('app.services.run_report_service.report_text_and_sources', return_value=('', {})), \
             patch.object(service, 'execute') as write:
            result = service.get_report(None, user(), 'run', 'item')
        self.assertIn('需重新运行获取原文引用', result['content'])
        self.assertLess(result['content'].index('本次查阅资料'), result['content'].index('## 引用原文'))
        self.assertEqual(result['sources_json'], {})
        self.assertEqual(result['reviewed_content'], '人工定稿')
        self.assertNotIn('本次查阅资料', row['content'])
        write.assert_not_called()


class ReportReviewTests(unittest.TestCase):
    def _row(self):
        return {"id": "r1", "created_by": "u1", "report_kind": "item"}

    def test_saving_keeps_draft_status_and_keeps_ai_text(self):
        with patch.object(service, "fetch_one", return_value=self._row()), \
                patch.object(service, "execute") as write, \
                patch.object(service, "get_report", return_value={"id": "r1"}) as detail:
            service.review_report(None, user(), "r1", content="  药师改过  ", publish=False)
        self.assertEqual(write.call_args.args[2], ("药师改过", 0, "r1"))
        self.assertIn("reviewed_content", write.call_args.args[1])
        detail.assert_called_once()

    def test_publish_marks_the_report_reviewed(self):
        with patch.object(service, "fetch_one", return_value=self._row()), \
                patch.object(service, "execute") as write, \
                patch.object(service, "get_report", return_value={"id": "r1"}):
            service.review_report(None, user(), "r1", content="定稿", publish=True)
        self.assertEqual(write.call_args.args[2], ("定稿", 1, "r1"))

    def test_empty_content_is_rejected(self):
        with patch.object(service, "fetch_one", return_value=self._row()), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as invalid:
                service.review_report(None, user(), "r1", content="   ", publish=True)
        self.assertEqual(invalid.exception.status_code, 422)
        write.assert_not_called()

    def test_other_users_report_is_not_reviewable(self):
        with patch.object(service, "fetch_one", return_value={**self._row(), "created_by": "other"}), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.review_report(None, user("u1"), "r1", content="改", publish=True)
        self.assertEqual(denied.exception.status_code, 404)
        write.assert_not_called()

    def test_missing_report_is_404(self):
        with patch.object(service, "fetch_one", return_value=None):
            with self.assertRaises(HTTPException) as missing:
                service.review_report(None, user("boss", "admin"), "nope", content="改", publish=True)
        self.assertEqual(missing.exception.status_code, 404)


class ReportRemarkTests(unittest.TestCase):
    def _row(self):
        return {"id": "r1", "created_by": "u1", "report_kind": "item"}

    def test_owner_saves_remark_without_touching_status(self):
        with patch.object(service, "fetch_one", return_value=self._row()), \
                patch.object(service, "execute") as write:
            result = service.update_remark(None, user(), "r1", remark="  待复核  ", kind="item")
        sql, params = write.call_args.args[1], write.call_args.args[2]
        self.assertIn("SET remark = %s", sql)
        self.assertNotIn("status", sql)
        self.assertEqual(params, ("待复核", "r1"))
        self.assertEqual(result, {"id": "r1", "remark": "待复核"})

    def test_empty_remark_clears_the_value(self):
        with patch.object(service, "fetch_one", return_value=self._row()), \
                patch.object(service, "execute") as write:
            service.update_remark(None, user(), "r1", remark="   ")
        self.assertEqual(write.call_args.args[2], ("", "r1"))

    def test_other_users_report_is_not_editable(self):
        with patch.object(service, "fetch_one", return_value={**self._row(), "created_by": "other"}), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.update_remark(None, user(), "r1", remark="改")
        self.assertEqual(denied.exception.status_code, 404)
        write.assert_not_called()

    def test_admin_edits_any_report(self):
        with patch.object(service, "fetch_one", return_value={**self._row(), "created_by": "other"}), \
                patch.object(service, "execute") as write:
            service.update_remark(None, user("boss", "admin"), "r1", remark="改")
        write.assert_called_once()

    def test_missing_report_is_404(self):
        with patch.object(service, "fetch_one", return_value=None), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as missing:
                service.update_remark(None, user(), "nope", remark="改")
        self.assertEqual(missing.exception.status_code, 404)
        write.assert_not_called()


class ReportDeleteTests(unittest.TestCase):
    def test_owner_deletes_the_report_row(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "u1"}), \
                patch.object(service, "execute") as write:
            service.delete_report(None, user(), "r1", "item")
        sql, params = write.call_args.args[1], write.call_args.args[2]
        self.assertIn("DELETE FROM mda_medcase_result", sql)
        self.assertEqual(params, ("r1",))

    def test_other_users_report_is_not_deletable(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "other"}), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.delete_report(None, user("u1"), "r1", "summary")
        self.assertEqual(denied.exception.status_code, 404)
        write.assert_not_called()

    def test_admin_deletes_any_report(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "other"}), \
                patch.object(service, "execute") as write:
            service.delete_report(None, user("boss", "admin"), "r1")
        write.assert_called_once()
        self.assertEqual(write.call_args.args[2], ("r1",))

    def test_missing_report_is_404(self):
        with patch.object(service, "fetch_one", return_value=None), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as missing:
                service.delete_report(None, user(), "nope")
        self.assertEqual(missing.exception.status_code, 404)
        write.assert_not_called()

    def test_job_history_is_left_alone(self):
        with patch.object(service, "fetch_one", return_value={"id": "r1", "created_by": "u1"}), \
                patch.object(service, "execute") as write:
            service.delete_report(None, user(), "r1")
        self.assertEqual(write.call_count, 1)
        for other in ("batch_job", "general_runs"):
            self.assertNotIn(other, write.call_args.args[1])


class SaveFromRunTests(unittest.TestCase):
    """对话里点「保存报告」：正文取运行那份，重复点幂等，不留空壳体。"""

    RUN = "run-1"

    def _one(self, conn, sql: str, params):
        if "FROM mda_medcase_result WHERE id" in sql:
            self._report_reads += 1
            return self._existing if self._report_reads == 1 else {"id": self.RUN}
        if "FROM general_runs WHERE run_id" in sql and "output" in sql:
            return {"output": "原文正文", "author_result_json": None, "agent_trace_json": None,
                    "trace_json": None, "skill_id": "skill-1"}
        if "FROM encounter_run_bindings" in sql:
            return {"encounter_id": "e1"}
        if "FROM encounter_identifiers" in sql:
            return {"normalized_value": "0468894-5"}
        if "FROM mda_medcase_info" in sql:
            return {"id": "McCase1"}
        if "FROM skills" in sql:
            return {"skill_name": "点评"}
        raise AssertionError(sql)

    def _save(self, progress=None, text="报告正文", sources=None, existing=None):
        self._existing = existing
        self._report_reads = 0
        with patch("app.services.skill_run_router_service.get_skill_run_progress",
                   return_value=progress or {"status": "success"}), \
                patch("app.services.run_report_service.report_text_and_sources",
                      return_value=(text, sources or {})), \
                patch.object(service, "fetch_one", side_effect=self._one), \
                patch.object(service, "execute") as write:
            result = service.save_from_run(None, user(), self.RUN)
        return result, write

    def test_stores_the_run_report_as_an_item_report(self):
        result, write = self._save(sources={"S1": {"quote": "原文"}})
        self.assertTrue(result["saved"])
        sql, params = write.call_args.args[1], write.call_args.args[2]
        self.assertIn("INSERT INTO mda_medcase_result", sql)
        self.assertIn("ON CONFLICT (id) DO NOTHING", sql)
        self.assertEqual(params[:5], (self.RUN, "McCase1", "skill-1", "点评报告", 4))
        self.assertEqual(params[5], "报告正文")
        self.assertEqual(params[6], "u1")
        self.assertIn("S1", params[7])

    def test_new_saved_run_keeps_knowledge_source_map(self):
        sources = {'S6': dict(source_kind='kb', source_ref='kb-ref', quote='规范原文', basis_status='unverified')}
        result, write = self._save(text='报告正文 [S6]', sources=sources)
        self.assertTrue(result['saved'])
        import json
        self.assertEqual(json.loads(write.call_args.args[2][7]), sources)

    def test_an_already_saved_run_is_not_written_again(self):
        result, write = self._save(existing={"id": self.RUN})
        self.assertFalse(result["saved"])
        write.assert_not_called()

    def test_a_run_with_no_report_body_is_refused(self):
        with self.assertRaises(HTTPException) as refused:
            self._save(text="  ")
        self.assertEqual(refused.exception.status_code, 422)

    def test_a_run_that_has_not_succeeded_is_refused(self):
        with self.assertRaises(HTTPException) as refused:
            self._save(progress={"status": "running"})
        self.assertEqual(refused.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
