"""Pure checks for medcase list filters and owner-only writes; no database."""
import unittest
from datetime import date
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import medcase_service as service


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


READER = user()


class MedcaseServiceTests(unittest.TestCase):
    def test_workstation_search_binds_all_identifiers_before_source_pagination(self):
        with patch.object(service, "fetch_one", side_effect=[None, {"n": 1}]) as count, \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_medcases(None, user(), {"q": " 病案号 ", "admission": "outpatient"},
                                  page=2, page_size=9, order_by="created_at", order_dir="desc")
        _, sql, params = query.call_args.args
        self.assertIn("patient_name ILIKE %s OR patient_code ILIKE %s OR visit_number ILIKE %s OR mc_code ILIKE %s", sql)
        self.assertIn("visit_type = 1", sql)
        self.assertEqual(params, (*(["%病案号%"] * 4), 9, 9))
        self.assertEqual(count.call_args.args[2], tuple(["%病案号%"] * 4))

    def test_stay_filters_require_the_selected_summary_to_have_discharge_information(self):
        for admission in ("inpatient", "discharged"):
            with self.subTest(admission=admission):
                predicate, params = service._case_info_predicate({"admission": admission})
                self.assertIn("visit_type = 2 AND summary ? 'discharge_date'", predicate)
                self.assertIn("NULLIF(btrim(summary->>'discharge_date'), '') IS NULL", predicate)
                self.assertEqual("NOT (" in predicate, admission == "discharged")
                self.assertEqual(params, [])

    def test_list_binds_filters_and_rejects_unknown_sort_column(self):
        rows = [{"id": "a", "userid": "u1", "platform_user_id": None}, {"id": "b", "userid": "other", "platform_user_id": None}]
        with patch.object(service, "fetch_one", side_effect=[{"owner": None}, {"n": 2}]), \
                patch.object(service, "fetch_all", side_effect=[rows, []]) as query, \
                patch.object(service.medcase_read_state, "read_states", return_value={}), \
                patch.object(service.medcase_categories, "attach"):
            result = service.list_medcases(None, user(), {"patient_name": " 张 ", "visit_type": 2, "created_to": "2026-01-02"},
                                           page=3, page_size=10, order_by="id; DROP", order_dir="asc")
        _, sql, params = query.call_args_list[0].args
        self.assertIn("ORDER BY created_at ASC", sql)
        self.assertEqual(params, ("%张%", 2, "2026-01-02", 10, 20))
        self.assertEqual([r["can_edit"] for r in result["items"]], [True, False])
        self.assertEqual(result["total"], 2)

    def test_non_owner_cannot_write_but_admin_can(self):
        row = {"id": "a", "userid": "owner", "platform_user_id": None}
        with patch.object(service, "fetch_one", side_effect=[row, None, row, None]), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.delete_medcase(None, user("intruder"), "a")
            self.assertEqual(denied.exception.status_code, 403)
            write.assert_not_called()
            service.delete_medcase(None, user("boss", "admin"), "a")
            write.assert_called_once()

    def test_detail_list_binds_filters_and_labels_rows(self):
        case = {"id": "mc1", "userid": "owner", "platform_user_id": None}
        rows = [{"id": "d1", "data_source": "LONGTERM_ORDER", "data_type": "V_MEDICATION", "visit_date": None, "preview": "x"}]
        with patch.object(service, "fetch_one", side_effect=[case, {"n": 1}]), \
                patch.object(service, "fetch_all", return_value=rows) as query:
            result = service.list_medcase_details(None, READER, "mc1", category="LONGTERM_ORDER", keyword=" 氯化钠 ",
                                                  visit_date="2026-01-02", offset=100, limit=50)
        self.assertEqual(query.call_args.args[2], ("mc1", "LONGTERM_ORDER", "%氯化钠%", "2026-01-02", 50, 100))
        self.assertEqual(result["items"][0]["source_label"], "医嘱单（长期）")
        self.assertEqual(result["items"][0]["type_label"], "药品（每日）")
        self.assertEqual(result["total"], 1)

    def test_detail_of_another_case_is_not_found(self):
        with patch.object(service, "fetch_one", side_effect=[{"id": "mc1"}, None]):
            with self.assertRaises(HTTPException) as missing:
                service.get_medcase_detail(None, READER, "mc1", "detail-of-mc2")
        self.assertEqual(missing.exception.status_code, 404)

    def test_workspace_reads_this_users_patient_record_copy(self):
        case = {"id": "mc1", "userid": "owner", "platform_user_id": None}
        summary = {"data_json": {"gender": "女", "age": 32}}
        imported = {"mc1": {"version_id": "v1", "encounter_id": "e1", "last_read_at": "t"}}
        with patch.object(service, "fetch_one", side_effect=[case, summary, None]), \
                patch.object(service, "fetch_all", return_value=[{"data_source": "SUMMARY", "n": 1}]), \
                patch.object(service.medcase_read_state, "read_states", return_value=imported) as source:
            result = service.medcase_workspace(None, user("u9"), "mc1")
        source.assert_called_once_with(None, "u9", ["mc1"])
        self.assertEqual(result["record"], {"version_id": "v1", "encounter_id": "e1", "last_read_at": "t"})
        self.assertEqual(result["medcase"]["read_state"], imported["mc1"])
        self.assertEqual(result["summary"], {"gender": "女", "age": 32})
        self.assertEqual(result["categories"], [{"key": "SUMMARY", "label": "病案摘要", "count": 1}])


def detail(detail_id, source, kind, data_json=None, content=""):
    return {"id": detail_id, "data_source": source, "data_type": kind, "visit_date": date(2026, 8, 5),
            "data_json": data_json, "data_content": content}


class MedcaseClinicalDetailsTests(unittest.TestCase):
    def test_order_date_groups_sort_source_start_and_never_split_a_day(self):
        def order(key, start, source="LONGTERM_ORDER", stop=""):
            raw = {"drug_name": key, "order_start_date": start, "order_end_date": stop} if source == "LONGTERM_ORDER" else {
                "drug_name": key, "execution_date": start}
            return detail(key, source, "MEDICATION", raw)

        # Deliberately unrelated visit_date and interleaved source dates/times.
        rows = [order("late", "2026-01-03 18:30:12"), order("unknown", None),
                order("temporary", "2026-01-03T08:00:00+08:00", "TEMPORARY_ORDER"),
                order("invalid", "2026-02-30"), order("clock-invalid", "2026-01-01 24:00")]
        rows += [order(f"same-{i:02}", "2026-01-01 09:00") for i in range(25)]
        rows += [order(f"day-{day}", f"2026-01-{day:02}") for day in (10, 8, 6, 4, 2)]
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=rows) as fetch, \
                patch.object(service, "fetch_one") as count:
            first = service.list_clinical_details(None, READER, "case", tab="orders", filter_key="all", page=1, group_by="start_date")
            second = service.list_clinical_details(None, READER, "case", tab="orders", filter_key="all", page=2, group_by="start_date")
        count.assert_not_called()
        self.assertNotIn(" LIMIT ", fetch.call_args.args[1])
        self.assertEqual(first["total"], 35)
        self.assertEqual((first["total_groups"], first["page_size"]), (8, 7))
        self.assertEqual([item["detail_id"] for item in first["items"][:25]], [f"same-{i:02}" for i in range(25)])
        self.assertEqual([item["detail_id"] for item in first["items"][25:]],
                         ["day-2", "temporary", "late", "day-4", "day-6", "day-8", "day-10"])
        self.assertEqual(first["items"][26]["fields"]["event_time_raw"], "2026-01-03T08:00:00+08:00")
        self.assertNotIn("stop_time", first["items"][0]["fields"])
        self.assertEqual([item["detail_id"] for item in second["items"]], ["unknown", "invalid", "clock-invalid"])

    def test_order_group_filters_apply_before_counting_groups_and_pages(self):
        for filter_key, source in (("longterm", "LONGTERM_ORDER"), ("temporary", "TEMPORARY_ORDER")):
            rows = [detail(str(day), source, "MEDICATION", {
                "drug_name": str(day), "order_start_date": f"2026-01-{day:02}", "execution_date": f"2026-01-{day:02}",
            }) for day in (9, 7, 5, 3, 1, 8, 6, 4, 2)]
            with self.subTest(filter=filter_key), patch.object(service, "_readable"), \
                    patch.object(service, "fetch_all", return_value=rows) as fetch:
                result = service.list_clinical_details(None, READER, "case", tab="orders", filter_key=filter_key, page=2, group_by="start_date")
            self.assertEqual(fetch.call_args.args[2], ("case", [source]))
            self.assertEqual([item["detail_id"] for item in result["items"]], ["8", "9"])
            self.assertEqual((result["total"], result["total_groups"]), (9, 9))

    def test_order_group_calendar_validation_preserves_source_precision(self):
        accepted = ("2024-02-29", "2026-01-02 03:04", "2026-01-02T03:04:05.120Z", "2026-01-02T23:30:00-08:00")
        invalid = ("2026-02-29", "0000-01-01", "2026-13-01", "2026-01-02 extra", "2026-01-02 03:60", "未知", "")
        for value in accepted + invalid:
            with self.subTest(value=value):
                key = service._order_start_key({"fields": {"start_time": value}})
                self.assertEqual(key[0], 0 if value in accepted else 1)
                if value in accepted:
                    self.assertEqual(key[1], value[:10])

    def test_grouping_is_only_available_for_orders(self):
        with patch.object(service, "_readable"), self.assertRaises(HTTPException) as failure:
            service.list_clinical_details(None, READER, "case", tab="labs", filter_key="all", page=1, group_by="start_date")
        self.assertEqual(failure.exception.status_code, 422)

    def test_case_info_filters_apply_to_total_and_page_using_the_selected_summary(self):
        filters = {"gender": "女", "age_min": 0, "age_max": 83,
                   "department": " 心脏 ", "diagnosis": "心律", "visit_type": 2}
        with patch.object(service, "fetch_one", side_effect=[None, {"n": 25}]) as count, \
                patch.object(service, "fetch_all", return_value=[]) as fetch:
            response = service.list_medcases(None, user(), filters, page=2, page_size=20,
                                             order_by="created_at", order_dir="desc")
        _, count_sql, count_params = count.call_args.args
        _, page_sql, page_params = fetch.call_args.args
        self.assertEqual(count_params, (2, "女", 0, 83, "%心脏%", "%心律%"))
        self.assertEqual(page_params, (*count_params, 20, 20))
        self.assertIn("WHERE " + count_sql.split(" WHERE ", 1)[1], page_sql)
        self.assertIn("ORDER BY (data_source = 'SUMMARY') DESC, id LIMIT 1", count_sql)
        self.assertIn("summary->>'diagnosis' ILIKE %s", count_sql)
        self.assertEqual(response["total"], 25)

    def test_missing_gender_and_single_age_bound(self):
        predicate, params = service._case_info_predicate({"gender": "无", "age_max": 0})
        self.assertIn("THEN btrim(summary->>'gender') END, ''), '无') = '无'", predicate)
        self.assertIn("<= %s", predicate)
        self.assertNotIn(">= %s", predicate)
        self.assertEqual(params, [0])

    def test_list_enriches_only_current_page_and_preserves_zero(self):
        user = Mock(user_id="fixture", is_admin=True, role="member", access_profile="standard")
        rows = [{"id": "case-a"}, {"id": "case-b"}]
        summaries = [{"mcid": "case-a", "data_json": {
            "gender": "男", "age": 0, "department": "测试科", "diagnosis": "测试诊断", "summary": "不返回的全文",
        }}]
        conn = Mock()
        with patch.object(service, "fetch_one", side_effect=[{"owner": "fixture"}, {"n": 31}]), \
                patch.object(service, "fetch_all", side_effect=[rows, summaries]) as fetch, \
                patch.object(service.medcase_read_state, "read_states", return_value={}) as read, \
                patch.object(service.medcase_categories, "attach"):
            response = service.list_medcases(conn, user, {"patient_name": "测试"}, page=2, page_size=10,
                                             order_by="created_at", order_dir="desc")
        self.assertEqual(response["total"], 31)
        first, second = response["items"]
        fields = ("gender", "age", "department", "diagnosis")
        self.assertEqual(tuple(first[key] for key in fields), ("男", 0, "测试科", "测试诊断"))
        self.assertEqual(tuple(second[key] for key in fields), (None, None, None, None))
        self.assertNotIn("summary", first)
        self.assertEqual(fetch.call_args_list[0].args[2], ("%测试%", 10, 10))
        _, query, params = fetch.call_args.args
        self.assertIn("DISTINCT ON (mcid)", query)
        self.assertIn("ORDER BY mcid, (data_source = 'SUMMARY') DESC, id", query)
        self.assertEqual(params, (["case-a", "case-b"],))
        read.assert_called_once_with(conn, "fixture", ["case-a", "case-b"])

    def test_source_stay_status_does_not_hide_cases_without_summary_or_read_copy(self):
        rows = [{"id": "in", "visit_type": 2}, {"id": "out", "visit_type": 2},
                {"id": "missing", "visit_type": 2}, {"id": "clinic", "visit_type": 1}]
        summaries = [{"mcid": "in", "data_json": {"discharge_date": None, "bed_number": "01"}},
                     {"mcid": "out", "data_json": {"discharge_date": "2026-01-01"}}]
        with patch.object(service, "fetch_one", side_effect=[None, {"n": 4}]), \
                patch.object(service, "fetch_all", side_effect=[rows, summaries]), \
                patch.object(service.medcase_read_state, "read_states", return_value={}), \
                patch.object(service.medcase_categories, "attach"):
            result = service.list_medcases(None, user(), {}, page=1, page_size=9,
                                           order_by="created_at", order_dir="desc")
        self.assertEqual(result["total"], 4)
        self.assertEqual([row["admission_status"] for row in result["items"]],
                         ["inpatient", "discharged", None, "outpatient"])
        self.assertTrue(all(row["read_state"] is None for row in result["items"]))
        self.assertEqual(result["items"][0]["bed_number"], "01")

    def test_orders_and_course_use_source_filters_before_pagination(self):
        fixtures = [
            ("orders", "all", ["LONGTERM_ORDER", "TEMPORARY_ORDER"],
             detail("order-a", "LONGTERM_ORDER", "MEDICATION", {"drug_name": "示例药品"}), "示例药品"),
            ("orders", "longterm", ["LONGTERM_ORDER"],
             detail("order-a", "LONGTERM_ORDER", "MEDICATION", {"drug_name": "示例药品"}), "示例药品"),
            ("orders", "temporary", ["TEMPORARY_ORDER"],
             detail("order-b", "TEMPORARY_ORDER", "MEDICATION", {"drug_name": "临时用药"}), "临时用药"),
            ("course", "all", ["ADMISSION_RECORD", "COURSE_RECORD", "DISCHARGE_RECORD", "ULTRASOUND_REPORT"],
             detail("doc-a", "COURSE_RECORD", "COURSE_INFO", content="示例病程"), "日常病程记录"),
            ("course", "progress", ["COURSE_RECORD"],
             detail("doc-a", "COURSE_RECORD", "COURSE_INFO", content="示例病程"), "日常病程记录"),
            ("course", "admission", ["ADMISSION_RECORD"],
             detail("doc-b", "ADMISSION_RECORD", "CHIEF_COMPLAINT", content="示例主诉"), "入院记录"),
        ]
        for tab, filter_key, sources, row, name in fixtures:
            with self.subTest(tab=tab, filter=filter_key), patch.object(service, "_readable"), \
                    patch.object(service, "fetch_one", return_value={"n": 21}) as count, \
                    patch.object(service, "fetch_all", return_value=[row]) as fetch:
                result = service.list_clinical_details(Mock(), READER, "case-a", tab=tab, filter_key=filter_key, page=2)
                self.assertEqual(count.call_args.args[2], ("case-a", sources))
                self.assertEqual(fetch.call_args.args[2], ("case-a", sources, 20, 20))
                self.assertEqual(result["total"], 21)
                self.assertEqual(result["items"][0]["detail_id"], row["id"])
                self.assertEqual(result["items"][0]["fields"]["name"], name)

    def test_course_items_carry_source_and_type_labels_for_section_headings(self):
        rows = [detail("doc-b", "ADMISSION_RECORD", "CHIEF_COMPLAINT", content="示例主诉"),
                detail("doc-c", "ADMISSION_RECORD", "PHYSICAL_EXAMINATION", content="示例查体")]
        with patch.object(service, "_readable"), patch.object(service, "fetch_one", return_value={"n": 2}), \
                patch.object(service, "fetch_all", return_value=rows):
            result = service.list_clinical_details(Mock(), READER, "case-a", tab="course", filter_key="admission", page=1)
        self.assertEqual([(item["source_label"], item["type_label"], item["data_type"]) for item in result["items"]],
                         [("入院记录", "主诉", "CHIEF_COMPLAINT"), ("入院记录", "体格检查", "PHYSICAL_EXAMINATION")])

    def test_diagnoses_follow_explicit_cover_labels(self):
        row = detail("cover", "CASE_COVER", "COVER", content="主要诊断：示例甲 I49.9\n其他诊断：示例乙 I10")
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=[row]):
            for filter_key, expected in (("all", ["示例甲", "示例乙"]), ("primary", ["示例甲"]), ("other", ["示例乙"])):
                with self.subTest(filter=filter_key):
                    result = service.list_clinical_details(Mock(), READER, "case-a", tab="diagnosis", filter_key=filter_key, page=1)
                    self.assertEqual([item["fields"]["name"] for item in result["items"]], expected)
                    self.assertEqual(result["total"], len(expected))
                    self.assertTrue(all(item["detail_id"] == "cover" for item in result["items"]))

    def test_only_explicit_abnormal_labs_count_toward_filtered_pages(self):
        normal = detail("normal", "LABORATORY_REPORT", "LAB_ITEM", {"item_value": 0, "abnormal_flag": "normal"})
        missing = detail("missing", "LABORATORY_REPORT", "LAB_ITEM", {"item_value": 100})
        rows = [normal, missing] + [
            detail(str(index), "LABORATORY_REPORT", "LAB_ITEM", {"item_value": index, "abnormal_flag": "↑"})
            for index in range(21)
        ]
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=rows):
            result = service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="abnormal", page=2)
        self.assertEqual(result["total"], 21)
        self.assertEqual([item["detail_id"] for item in result["items"]], ["20"])
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=[normal]):
            result = service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="all", page=1)
        self.assertEqual(result["items"][0]["fields"]["result"], "0")

    def test_lab_rows_without_item_or_result_are_counted_not_shown(self):
        header = detail("header", "LABORATORY_REPORT", "LAB_ITEM",
                        {"order_id": "2610124738", "test_time": "2026-10-12 11:12:22", "specimen_type": "尿"})
        item = detail("item", "LABORATORY_REPORT", "LAB_ITEM", {"item_name": "肌酐", "item_value": 80})
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=[header, item]):
            result = service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="all", page=1)
        self.assertEqual([row["detail_id"] for row in result["items"]], ["item"])
        self.assertEqual((result["total"], result["empty_lab_rows"]), (1, 1))

    def test_lab_rows_with_results_only_in_text_or_a_flag_are_kept_for_review(self):
        # Review case: the JSON is empty but the text names the item and its result.
        text_only = detail("text", "LABORATORY_REPORT", "LAB_ITEM", {},
                           content="## 检验项目: 肌酐\n- 检验结果: 180 μmol/L [high]\n- 标本类型: 静脉血")
        flagged = detail("flag", "LABORATORY_REPORT", "LAB_ITEM", {"abnormal_flag": "high", "specimen_type": "尿"})
        broken = detail("broken", "LABORATORY_REPORT", "LAB_ITEM", "{not json")
        header = detail("header", "LABORATORY_REPORT", "LAB_ITEM", {"order_id": "1", "specimen_type": "痰"},
                        content="- 检验时间: 2026-10-12 11:12:22\n- 标本类型: 痰")
        rows = [text_only, flagged, broken, header]
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=rows):
            shown = service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="all", page=1)
            abnormal = service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="abnormal", page=1)
        self.assertEqual([row["detail_id"] for row in shown["items"]], ["text", "flag", "broken"])
        self.assertTrue(all(row["needs_review"] for row in shown["items"]))
        self.assertEqual(shown["empty_lab_rows"], 1)
        self.assertEqual([row["detail_id"] for row in abnormal["items"]], ["text", "flag", "broken"])

    def test_lab_query_reads_the_text_needed_to_judge_empty_rows(self):
        with patch.object(service, "_readable"), patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="all", page=1)
        self.assertNotIn("NULL AS data_content", query.call_args.args[1])

    def test_invalid_filter_is_rejected(self):
        with patch.object(service, "_readable"), self.assertRaises(HTTPException) as failure:
            service.list_clinical_details(Mock(), READER, "case-a", tab="labs", filter_key="primary", page=1)
        self.assertEqual(failure.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
