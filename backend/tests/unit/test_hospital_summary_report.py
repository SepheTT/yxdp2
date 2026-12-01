"""院内报告正文拼接：直接复用单项运行已核对的结果，不调用模型；无数据库。"""
import json
import re
import unittest
from unittest.mock import patch

from app.services import hospital_summary_report as summary

ENCOUNTER = {"encounter_id": "e1", "version_id": "v1"}
UUID = "f39e2455-bdc0-41ec-8de8-9cf1d794bca7"


def basis(quote, ref="E0001"):
    return {"role": "object_original", "quote": quote, "wire_ref": ref, "source_ref": "src-" + ref,
            "start": 0, "end": len(quote),
            "locator": {"kind": "snapshot_detail", "detail_id": "d" + ref, "unit_id": "detail:x:0",
                        "version_id": "v1", "parse_run_id": "p1", "detail_start": 0, "detail_end": len(quote)}}


def item(code, **extra):
    return {"object_id": "o1", "check_id": "c1", "object_name": extra.pop("name", "注射用艾司奥美拉唑钠"),
            "check_label": extra.pop("aspect", "适应证"), "conclusion_code": code, "origin": "model",
            "adoption_status": "adopted", "completion_state": "done", "conclusion": extra.pop("conclusion", ""),
            "reason": "", "recommendation": "", "basis": [], "gap_reasons": [], "evidence_warnings": [], **extra}


CHECK_REPORT = {"schema_version": "check_items/v1", "encounter_ref": ENCOUNTER, "items": [
    item("issue", conclusion="有问题", reason="依据 E0001，诊断无消化道疾病，缺乏适应证依据。",
         recommendation="补充适应证说明或停用。", basis=[basis("- 药品名称: 注射用艾司奥美拉唑钠")],
         policy_notice="此项按通用判断（未定院内口径）",
         evidence_warnings=[{"code": "reference_original_basis_missing"}]),
    item("manual_required", aspect="疗程", completion_state="manual_required",
         reason="病程未写明停药时间。", gap_reasons=["object_original_not_delivered"]),
    item("not_checked", aspect="剂量频次", completion_state="not_checked", origin="host_missing",
         gap_reasons=["budget_exhausted"]),
    item("no_concern", aspect="静脉转口服", conclusion="未见问题", reason="不应出现在报告里的正常项理由"),
]}
STATE = {"state": "complete", "label": "已完成", "scope_note": "有 2 条记录需人工核对是否属于检查范围。",
         "pending": [], "manual": [], "stop_reasons": [], "can_claim_clear": False}


def runs(rows):
    def fetch_one(conn, sql, params=()):
        if "FROM users" in sql:
            return {"role": "member"}
        if "FROM general_runs" in sql:
            return rows.get(params[0])
        return None
    return fetch_one


def internal_words(text):
    return re.findall(r"[a-z][a-z0-9]*_[a-z0-9_]+|[A-Z]{3,}_[A-Z_]+|[0-9a-f]{8}-[0-9a-f]{4}-|\bE\d{4}\b|来源 ID", text)


class PatientSummaryTests(unittest.TestCase):
    job = {"id": "j1", "created_by": "u1"}
    patient = {"patient_id": "m1"}

    def setUp(self):
        self.patches = [
            patch("app.services.check_result_completion.for_saved_run", return_value=STATE),
            patch("app.services.patient_record_report_presentation.record_identity",
                  return_value={"label": "病案号 MC03546"}),
            # 台账回执校验另有专门测试；这里只看排版。
            patch.object(summary, "_check_items_verified", return_value=True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def build(self, items, rows):
        with patch.object(summary, "fetch_all", return_value=items), \
                patch.object(summary, "fetch_one", side_effect=runs(rows)):
            return summary.patient_summary(None, self.job, self.patient)

    def test_one_failed_one_succeeded_still_builds_with_sources_and_chinese_reason(self):
        items = [
            {"agent_name": "住院PPI用药点评", "status": "失败", "result_id": None,
             "error_msg": "智能体当前不可运行（{'code': 'PATIENT_RECORD_SOURCE_UNSUPPORTED', "
                          "'message': '所选病历是早期导入的版本，这个技能读不了。'}）"},
            {"agent_name": "用药点评", "status": "已完成", "result_id": "run1"},
        ]
        rows = {"run1": {"run_id": "run1", "user_id": "u1", "status": "success", "output": "原始输出 " + UUID,
                         "output_object_json": json.dumps(CHECK_REPORT), "author_result_json": None}}
        text, sources = self.build(items, rows)

        self.assertIn("# 患者综合报告", text)
        self.assertIn("病案号 MC03546", text)
        self.assertIn("## 1. 住院PPI用药点评\n本项未完成：所选病历是早期导入的版本，这个技能读不了。", text)
        self.assertIn("## 2. 用药点评", text)
        self.assertIn("**检查结果**：发现 1 个问题，另有 1 项需人工确认", text)
        self.assertIn("有 2 条记录需人工核对是否属于检查范围。", text)
        # 问题项：理由带出处编号，建议、口径提示与证据提示都翻成中文
        self.assertIn("**注射用艾司奥美拉唑钠 · 适应证**（有问题）", text)
        self.assertRegex(text, r"理由：依据 ?本条原文，诊断无消化道疾病，缺乏适应证依据。 \[S1\]")
        self.assertIn("缺少本项规范资料原文依据", text)
        self.assertIn("此项按通用判断（未定院内口径）", text)
        # 需人工项写原因，未完成项写原因，正常项只计数
        self.assertIn("### 需人工确认", text)
        self.assertIn("该对象原文未实际交付", text)
        self.assertIn("### 未完成的检查项", text)
        self.assertNotIn("不应出现在报告里的正常项理由", text)
        self.assertIn("未见问题 1 项", text)
        # 附录与来源映射一一对应，可定位回病历
        self.assertIn("## 引用原文\n[S1] 病历原文\n- 药品名称: 注射用艾司奥美拉唑钠", text)
        self.assertEqual(list(sources), ["S1"])
        self.assertEqual(sources["S1"]["encounter_id"], "e1")
        self.assertEqual(sources["S1"]["locator"]["detail_id"], "dE0001")
        self.assertEqual(internal_words(text), [])

    def test_no_finished_item_means_no_summary(self):
        items = [{"agent_name": "a", "status": "失败", "result_id": None, "error_msg": "x"}]
        self.assertIsNone(self.build(items, {}))

    def test_author_shaped_result_reads_back_sealed_record_quote(self):
        view = {"source": "author", "state": "done", "state_label": "", "conclusion": None, "fields": [],
                "sections": [{"key": "s1", "title": "出院带药段",
                              "text": "- 左甲状腺素钠片，口服。【出处：R1】", "sources": ["R1"]}],
                "refs": {"R1": {"source_kind": "record", "quote": "", "checkpoint_locator_only": True,
                                "source_ref": "r1", "version_id": "v1", "unit_id": "detail:y:0"}},
                "attention": [{"text": "本次未做语义复核。出处链接用于查看原文。"}]}
        rows = {"run2": {"run_id": "run2", "user_id": "u1", "status": "success", "output": "",
                         "output_object_json": json.dumps({"encounter_ref": ENCOUNTER}),
                         "author_result_json": json.dumps({"shape": {"kind": "sections"}})}}
        items = [{"agent_name": "出院小结出院带药段", "status": "已完成", "result_id": "run2"}]
        with patch("app.services.skill_result_view_service.run_view", return_value=view) as read, \
                patch("app.services.patient_record_access.writing_excerpt_reader",
                      return_value=lambda ref: "# 药品信息\n- 药品名称: 左甲状腺素钠片"):
            text, sources = self.build(items, rows)
        read.assert_called_once_with(None, "run2", user_id="u1", role="member")
        self.assertIn("### 出院带药段\n- 左甲状腺素钠片，口服。[S1]", text)
        self.assertIn("[S1] 病历原文\n//# 药品信息\n- 药品名称: 左甲状腺素钠片", text)
        self.assertEqual(sources["S1"]["encounter_id"], "e1")
        self.assertNotIn("【出处", text)
        self.assertEqual(internal_words(text), [])

    def test_unreadable_run_reports_in_chinese_and_others_still_render(self):
        items = [{"agent_name": "坏的", "status": "已完成", "result_id": "gone"},
                 {"agent_name": "好的", "status": "已完成", "result_id": "run1"}]
        rows = {"run1": {"run_id": "run1", "user_id": "u1", "status": "success", "output": "",
                         "output_object_json": json.dumps(CHECK_REPORT), "author_result_json": None}}
        text, _ = self.build(items, rows)
        self.assertIn("## 1. 坏的\n" + summary.UNREADABLE, text)
        self.assertIn("1 个有结果，1 个未完成或无法读取", text)
        self.assertIn("[S1]", text)


class PlainTextTests(unittest.TestCase):
    def test_internal_codes_and_ids_are_removed_or_translated(self):
        text = summary.plain(f"证据提示：reference_original_basis_missing（来源 {UUID}） abcdef0123456789abcdef0123456789")
        self.assertIn("缺少本项规范资料原文依据", text)
        self.assertEqual(internal_words(text), [])

    def test_failure_reason_without_chinese_falls_back(self):
        self.assertEqual(summary.failure_reason("RuntimeError: boom_failed"), "运行未完成。")


if __name__ == "__main__":
    unittest.main()
