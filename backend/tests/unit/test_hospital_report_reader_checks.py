"""院内报告第二轮评审修复：主线结果校验、读取时按当前读者核对原文、出处编号与逐行结果；无数据库。"""
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import batch_job_service as jobs
from app.services import batch_job_worker as worker
from app.services import hospital_summary_report as summary
from app.services import medcase_report_service as reports

ENCOUNTER = {"encounter_id": "e1", "version_id": "v1"}
STATE = {"state": "complete", "label": "已完成", "pending": [], "manual": [], "stop_reasons": []}


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


def check_report(reason):
    return {"schema_version": "check_items/v1", "encounter_ref": ENCOUNTER, "items": [
        {"object_id": "o1", "check_id": "c1", "object_name": "合成药品甲", "check_label": "适应证",
         "conclusion_code": "issue", "origin": "model", "adoption_status": "adopted", "completion_state": "done",
         "conclusion": "有问题", "reason": reason, "recommendation": "", "basis": [], "gap_reasons": [],
         "evidence_warnings": []}]}


def runs(rows):
    def fetch_one(conn, sql, params=()):
        if "FROM users" in sql:
            return {"role": "member"}
        if "FROM general_runs" in sql:
            return rows.get(params[0])
        return None
    return fetch_one


class Base(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch("app.services.check_result_completion.for_saved_run", return_value=STATE),
            patch("app.services.patient_record_report_presentation.record_identity",
                  return_value={"label": "病案号 MC03546"}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def summary(self, items, rows):
        with patch.object(summary, "fetch_all", return_value=items), \
                patch.object(summary, "fetch_one", side_effect=runs(rows)):
            return summary.patient_summary(None, {"id": "j1", "created_by": "u1"}, {"patient_id": "m1"})

    def single(self, rows, run_id):
        with patch.object(summary, "fetch_one", side_effect=runs(rows)):
            return summary.run_report(None, run_id)


class MainlineResultCheckTests(Base):
    """P1 院内报告绕过主线结果校验。"""

    def test_ledger_without_valid_receipt_is_marked_unverifiable_and_others_still_render(self):
        rows = {"bad": {"run_id": "bad", "user_id": "u1", "output": "",
                        "output_object_json": json.dumps(check_report("回执不符的结论。"))},
                "good": {"run_id": "good", "user_id": "u1", "output": "",
                         "output_object_json": json.dumps(check_report("回执相符的结论。"))}}
        items = [{"agent_name": "坏", "status": "已完成", "result_id": "bad"},
                 {"agent_name": "好", "status": "已完成", "result_id": "good"}]
        with patch.object(summary, "_check_items_verified", side_effect=lambda run, report: run["run_id"] == "good"):
            text, _ = self.summary(items, rows)
        self.assertIn("## 1. 坏\n" + summary.UNVERIFIED, text)
        self.assertNotIn("回执不符的结论", text)
        self.assertIn("回执相符的结论", text)
        self.assertIn("1 个有结果，1 个未完成或无法读取", text)

    def test_real_receipt_check_rejects_a_ledger_with_no_submission_receipt(self):
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "", "trace_json": "{}", "inputs_json": "{}",
                      "output_object_json": json.dumps(check_report("无回执的结论。"))}}
        text, sources = self.single(rows, "r")  # 单项报告与流式终态正文同一入口
        self.assertTrue(text.endswith(summary.UNVERIFIED))
        self.assertNotIn("无回执的结论", text)
        self.assertEqual(sources, {})

    def test_declared_author_shape_without_author_result_never_uses_raw_output(self):
        snapshot = {"output_schema": {"author_shape": {"kind": "sections", "sections": [
            {"key": "s1", "title": "一、结论"}]}}}
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "模型未经核对的原文结论",
                      "output_object_json": "{}", "author_result_json": None,
                      "skill_version_snapshot_json": json.dumps(snapshot)}}
        text, _ = self.single(rows, "r")
        self.assertEqual(text, summary.UNFORMATTED)

    def test_author_result_that_main_view_does_not_accept_never_uses_raw_output(self):
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "模型未经核对的原文结论",
                      "output_object_json": "{}",
                      "author_result_json": json.dumps({"shape": {"kind": "sections"}})}}
        for view in ({"source": "host"}, {"source": "author", "organized": False, "sections": []}):
            with self.subTest(view=view), patch("app.services.skill_result_view_service.run_view", return_value=view), \
                    patch("app.services.patient_record_access.writing_excerpt_reader", return_value=None):
                text, _ = self.single(rows, "r")
            self.assertEqual(text, summary.UNFORMATTED)

    def test_plain_skill_without_declared_shape_still_reports_its_output(self):
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "普通技能的回答", "output_object_json": "{}",
                      "author_result_json": None, "skill_version_snapshot_json": "{}"}}
        text, _ = self.single(rows, "r")
        self.assertIn("普通技能的回答", text)
        self.assertIn(summary.NO_SOURCES, text)


class CitationNumberTests(Base):
    """P1 未核对的句子会链接到另一句的出处。"""

    def test_only_verified_structured_refs_become_clickable_numbers(self):
        view = {"source": "author", "state": "done", "fields": [],
                "sections": [{"key": "s1", "title": "正文",
                              "text": "未核对的句子 [S1]。已核对的句子【出处：R1】", "sources": ["R1"]}],
                "refs": {"R1": {"source_kind": "record", "quote": "合成原文甲", "version_id": "v1"}}}
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "", "output_object_json": "{}",
                      "author_result_json": json.dumps({"shape": {"kind": "sections"}})}}
        with patch("app.services.skill_result_view_service.run_view", return_value=view), \
                patch("app.services.patient_record_access.writing_excerpt_reader", return_value=None):
            text, sources = self.single(rows, "r")
        body = text.split("## 引用原文")[0]
        self.assertIn("未核对的句子 ［S1］。", body)
        self.assertIn("已核对的句子[S1]", body)
        self.assertEqual(body.count("[S1]"), 1)
        self.assertEqual(list(sources), ["S1"])

    def test_literal_marker_in_ledger_reason_is_not_clickable(self):
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "",
                      "output_object_json": json.dumps(check_report("模型自写的标记 [S3] 不是出处。"))}}
        with patch.object(summary, "_check_items_verified", return_value=True):
            text, _ = self.single(rows, "r")
        self.assertIn("［S3］", text)
        self.assertNotIn("[S3]", text)


class TableRowsTests(Base):
    """P2 作者视图逐行结论带出值、待核说明和出处。"""

    def test_each_row_carries_values_pending_note_and_sources(self):
        view = {"source": "author", "state": "done",
                "fields": [{"key": "drug", "label": "药品", "value": ""}, {"key": "judge", "label": "判断", "value": ""}],
                "sections": [], "refs": {"R1": {"source_kind": "record", "quote": "合成医嘱行", "version_id": "v1"}},
                "table_rows": [
                    {"id": "u1", "values": {"drug": "合成药品甲", "judge": "合理"}, "sources": ["R1"], "state": "done"},
                    {"id": "u2", "values": {"drug": "合成药品乙"}, "sources": [], "state": "manual_required",
                     "citation_notes": ["这一行的出处未能核实"]}]}
        rows = {"r": {"run_id": "r", "user_id": "u1", "output": "", "output_object_json": "{}",
                      "author_result_json": json.dumps({"shape": {"kind": "row"}})}}
        with patch("app.services.skill_result_view_service.run_view", return_value=view), \
                patch("app.services.patient_record_access.writing_excerpt_reader", return_value=None):
            text, sources = self.single(rows, "r")
        self.assertIn("1. 药品：合成药品甲；判断：合理 [S1]", text)
        self.assertIn("2. 药品：合成药品乙；判断：—（待人工核对）", text)
        self.assertIn("说明：这一行的出处未能核实。", text)
        self.assertNotIn("结果：—", text)
        self.assertNotIn("**药品**", text)
        self.assertEqual(list(sources), ["S1"])


class ReadBackCountTests(Base):
    """P2 按实际读回成功数决定是否出报告。"""

    def test_only_finished_item_unreadable_produces_no_report(self):
        with self.assertRaises(summary.NoReadableResult):
            self.summary([{"agent_name": "坏", "status": "已完成", "result_id": "gone"}], {})

    def test_worker_marks_patient_failed_without_a_report(self):
        patient = {"id": "p1", "job_id": "j1", "patient_id": "m1", "report_id": "r1"}
        with patch("app.services.hospital_summary_report.patient_summary", side_effect=summary.NoReadableResult()), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, patient, {"id": "j1", "group_name": "组", "created_by": "u1"})
        sqls = [c.args[1] for c in write.call_args_list]
        self.assertFalse([s for s in sqls if "INSERT INTO mda_medcase_result" in s])
        self.assertIn("status='失败'", sqls[-1])
        self.assertNotIn("已完成", sqls[-1])


class LegacySummaryNodeTests(unittest.TestCase):
    """P2 推进患者时终结旧调度遗留的汇总节点并清租约。"""

    def test_advancing_a_patient_closes_its_active_summary_nodes(self):
        patient = {"id": "p1", "job_id": "j1", "patient_id": "m1", "report_id": "r1"}
        with patch("app.services.hospital_summary_report.patient_summary", return_value=None), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, patient, {"id": "j1", "group_name": "组", "created_by": "u1"})
        node = [c.args for c in write.call_args_list if "batch_job_summary_nodes" in c.args[1]]
        self.assertEqual(len(node), 1)
        self.assertIn("execution_token=NULL, lease_until=NULL", node[0][1])
        self.assertIn("status IN ('待处理','运行中')", node[0][1])
        self.assertEqual(node[0][2], ("p1",))


class PlainCodeBoundaryTests(unittest.TestCase):
    """P2 英文代码紧贴中文时也能识别，临床缩写保留。"""

    def test_codes_adjacent_to_chinese_are_removed(self):
        self.assertEqual(summary.plain("原因是PATIENT_RECORD_SOURCE_UNSUPPORTED请重试"), "原因是请重试")
        self.assertNotIn("_", summary.plain("提示reference_original_basis_missing。"))
        self.assertNotIn("abcdef", summary.plain("编号abcdef0123456789abcdef0123456789见上"))

    def test_clinical_abbreviations_are_kept(self):
        text = "PPI 每日q12h，ALT升高，HbA1c 7.2%，CYP2C19"
        self.assertEqual(summary.plain(text), text)


RECORD_QUOTE = "- 药品名称: 合成药品甲 静脉滴注"
KB_QUOTE = "合成说明书正文：成人每日一次"


def saved_row(**extra):
    content = ("# 患者综合报告\n结论一 [S1]，结论二 [S2]，结论三 [S3]\n\n## 引用原文\n"
               f"[S1] 病历原文（出院记录 第2页）\n{RECORD_QUOTE}\n\n"
               f"[S2] 参考资料《合成说明书》\n{KB_QUOTE}\n\n"
               "[S3] 依据资料《说明书数据包》\n数据包公开原文\n")
    return dict(id="s1", report_kind="summary", created_by="u1", content=content,
                reviewed_content=f"药师定稿：{RECORD_QUOTE}\n\n## 引用原文\n[S1] 病历原文\n{RECORD_QUOTE}\n",
                sources_json={"S1": {"source_kind": "record", "quote": RECORD_QUOTE, "version_id": "v1",
                                     "encounter_id": "e1"},
                              "S2": {"source_kind": "kb", "quote": KB_QUOTE, "document_id": "doc1"},
                              "S3": {"quote": "数据包公开原文", "encounter_id": "e1"}}, **extra)


class ReaderSourceAccessTests(unittest.TestCase):
    """P1 保存报告后撤销来源权限，原文仍可读。"""

    def lost_access(self):
        return [patch("app.services.patient_record_access.version",
                      side_effect=HTTPException(404, "PATIENT_RECORD_VERSION_NOT_FOUND")),
                patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=[])]

    def test_report_detail_hides_originals_the_reader_can_no_longer_read(self):
        row = saved_row()
        p1, p2 = self.lost_access()
        with p1, p2, patch.object(reports, "fetch_one", return_value=row), patch.object(reports, "execute") as write:
            result = reports.get_report(None, user(), "s1", "summary")
        write.assert_not_called()
        for column in ("content", "reviewed_content"):
            self.assertNotIn(RECORD_QUOTE, result[column])
        self.assertNotIn(KB_QUOTE, result["content"])
        self.assertIn("[S1] 原文\n无权查看该原文", result["content"])
        self.assertIn("[S2] 原文\n无权查看该原文", result["content"])
        self.assertIn("[S3] 依据资料《说明书数据包》\n数据包公开原文", result["content"])
        self.assertIn("结论一 [S1]", result["content"])
        self.assertEqual(result["sources_json"]["S1"], {"source_kind": "record", "quote": "无权查看该原文",
                                                        "access_denied": True})
        self.assertTrue(result["sources_json"]["S2"]["access_denied"])
        self.assertEqual(result["sources_json"]["S3"]["quote"], "数据包公开原文")
        self.assertIn(RECORD_QUOTE, row["content"])  # 已保存的报告行不改

    def test_reader_who_still_has_access_sees_everything(self):
        row = saved_row()
        with patch("app.services.patient_record_access.version", return_value={}), \
                patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc1"]), \
                patch.object(reports, "fetch_one", return_value=row):
            result = reports.get_report(None, user(), "s1", "summary")
        self.assertEqual(result["content"], row["content"])
        self.assertEqual(result["sources_json"], row["sources_json"])

    def test_batch_patient_report_entry_applies_the_same_check(self):
        row = saved_row()
        p1, p2 = self.lost_access()
        with p1, p2, patch.object(jobs, "owned_job", return_value={}), patch.object(jobs, "fetch_one", return_value=row):
            result = jobs.patient_report(None, user(), "j1", "p1")
        self.assertNotIn(RECORD_QUOTE, result["content"])
        self.assertNotIn(KB_QUOTE, result["content"])
        self.assertNotIn("sources_json", result)

    def test_item_report_candidates_are_read_as_the_current_reader(self):
        row = dict(id="run", report_kind="item", created_by="u1", content="正文", sources_json={})
        with patch.object(reports, "fetch_one", side_effect=[row, {"user_id": "u1"}]), \
                patch("app.services.run_report_service.report_text_and_sources", return_value=("", {})) as load:
            reports.get_report(None, user(), "run", "item")
        self.assertEqual(load.call_args.kwargs, {"user_id": "u1", "role": "member"})


if __name__ == "__main__":
    unittest.main()
