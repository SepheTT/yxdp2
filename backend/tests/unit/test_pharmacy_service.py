from __future__ import annotations

import io
import unittest
from datetime import date, timedelta
from typing import Any

from openpyxl import Workbook

from app.services import pharmacy_service as service


def _workbook_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class TestPharmacyTemplates(unittest.TestCase):
    def test_templates_follow_field_semantics(self) -> None:
        self.assertEqual(
            service.TEMPLATES["stock"],
            ["药品名称", "规格", "单位", "生产厂商", "库存数量"],
        )
        self.assertEqual(
            service.TEMPLATES["consumption"],
            ["药品名称", "生产商", "规格", "单位", "处方出库数", "摆药出库数"],
        )
        self.assertEqual(
            service.TEMPLATES["trace"],
            ["药品名称", "规格", "生产厂家", "批价", "有效期", "批号", "追溯码"],
        )

    def test_template_workbook_is_readable_and_keeps_headers(self) -> None:
        from openpyxl import load_workbook

        content, filename = service.template_workbook("trace")
        self.assertTrue(filename.endswith(".xlsx"))
        workbook = load_workbook(io.BytesIO(content), read_only=True)
        sheet = workbook[workbook.sheetnames[0]]
        header = [cell for cell in next(sheet.iter_rows(values_only=True))]
        self.assertEqual(header, service.TEMPLATES["trace"])


class TestPharmacyParsing(unittest.TestCase):
    def test_parse_stock_skips_title_rows_and_blank_drugs(self) -> None:
        content = _workbook_bytes(
            ["药品名称", "规格", "单位", "生产厂商", "库存数量"],
            [
                ["阿司匹林肠溶片", "100mg*30片", "盒", "拜耳", "1,200"],
                [None, None, None, None, None],
                ["", "10mg", "支", "某厂", 3],
            ],
        )
        rows = service.parse_table("库存.xlsx", content, "stock")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["drug_name"], "阿司匹林肠溶片")
        self.assertEqual(rows[0]["spec"], "100mg*30片")
        self.assertEqual(rows[0]["qty"], 1200.0)

    def test_parse_consumption_follows_template_without_document_column(self) -> None:
        content = _workbook_bytes(
            service.TEMPLATES["consumption"],
            [["氯化钠注射液", "某厂", "500ml", "瓶", 20, 5]],
        )
        rows = service.parse_table("消耗.xlsx", content, "consumption")
        self.assertEqual(rows[0]["qty"], 25.0)
        self.assertEqual(rows[0]["payload"]["issue_document"], 0.0)
        self.assertEqual(rows[0]["payload"]["issue_prescription"], 20.0)
        self.assertEqual(rows[0]["payload"]["issue_dispense"], 5.0)

    def test_parse_consumption_accepts_legacy_document_column(self) -> None:
        content = _workbook_bytes(
            ["药品名称", "生产商", "规格", "单位", "单据出库数", "处方出库数", "摆药出库数"],
            [["氯化钠注射液", "某厂", "500ml", "瓶", 10, 20, 5]],
        )
        rows = service.parse_table("消耗.xlsx", content, "consumption")
        self.assertEqual(rows[0]["qty"], 35.0)
        self.assertEqual(rows[0]["payload"]["issue_document"], 10.0)

    def test_parse_trace_reads_expiry_and_batch(self) -> None:
        content = _workbook_bytes(
            service.TEMPLATES["trace"],
            [["头孢曲松钠", "1g", "某厂", 12.5, "2027/3/31", "B20250101", "8123456789"]],
        )
        rows = service.parse_table("追溯码.xlsx", content, "trace")
        self.assertEqual(rows[0]["expiry_date"], "2027-03-31")
        self.assertEqual(rows[0]["batch_no"], "B20250101")

    def test_xlsx_saved_with_xls_suffix_is_read_by_content(self) -> None:
        # 2026-11-13 现场的「摆药站库存.xls」实际是 xlsx（内容以 PK 开头）。
        # 按扩展名交给 xlrd 2.x 会抛 XLRDError，上传以 500 失败。
        content = _workbook_bytes(
            service.TEMPLATES["stock"],
            [["阿司匹林肠溶片", "100mg*30片", "盒", "拜耳", 12]],
        )
        rows = service.parse_table("摆药站库存.xls", content, "stock")
        self.assertEqual(rows[0]["drug_name"], "阿司匹林肠溶片")
        self.assertEqual(rows[0]["qty"], 12.0)

    def test_non_excel_xls_reports_a_validation_error(self) -> None:
        with self.assertRaises(service.PharmacyValidationError):
            service.parse_table("假表格.xls", b"not an excel file", "stock")

    def test_missing_header_is_reported(self) -> None:
        content = _workbook_bytes(["随便", "写点"], [["a", "b"]])
        with self.assertRaises(service.PharmacyValidationError):
            service.parse_table("坏文件.xlsx", content, "stock")

    def test_quantity_and_date_tolerance(self) -> None:
        self.assertEqual(service._parse_quantity("1,234.50 盒"), 1234.5)
        self.assertEqual(service._parse_quantity(None), 0.0)
        self.assertEqual(service._parse_date("2027-05"), "2027-05-31")
        self.assertEqual(service._parse_date("20270331"), "2027-03-31")
        self.assertEqual(service._parse_date(date(2027, 1, 2)), "2027-01-02")


class TestPharmacyLevels(unittest.TestCase):
    def setUp(self) -> None:
        self.today = date(2026, 11, 10)
        self.near = service._add_months(self.today, service.NEAR_EXPIRY_MONTHS)

    def test_near_expiry_is_clinical_even_when_overstocked(self) -> None:
        expiry = self.today + timedelta(days=60)
        self.assertEqual(service._level_for(1000, 1, expiry, self.today, self.near), "临床")

    def test_no_consumption_is_hard(self) -> None:
        self.assertEqual(service._level_for(10, 0, None, self.today, self.near), "困难")

    def test_more_than_two_months_of_stock_is_hard(self) -> None:
        self.assertEqual(service._level_for(100, 40, None, self.today, self.near), "困难")

    def test_more_than_one_month_of_stock_is_urgent(self) -> None:
        self.assertEqual(service._level_for(100, 60, None, self.today, self.near), "紧急")

    def test_consumption_covers_stock_is_normal(self) -> None:
        self.assertEqual(service._level_for(100, 150, None, self.today, self.near), "正常")
        self.assertEqual(service._level_for(0, 0, None, self.today, self.near), "正常")

    def test_slow_moving_matches_the_hard_level(self) -> None:
        # 困难（2 个月消耗不完）都是滞销；紧急、正常不是。
        self.assertTrue(service._is_slow_moving(10, 0))
        self.assertTrue(service._is_slow_moving(100, 40))
        self.assertFalse(service._is_slow_moving(100, 60))
        self.assertFalse(service._is_slow_moving(100, 50))
        self.assertFalse(service._is_slow_moving(0, 0))


class _FakeConn:
    pass


class TestPharmacyReport(unittest.TestCase):
    def test_report_merges_by_drug_and_spec_and_fills_owner(self) -> None:
        report = {
            "report_id": "r1", "title": "报表", "created_by": "u1", "created_by_name": "张三",
            "created_at": "2026-11-10T00:00:00+00:00", "updated_at": "2026-11-10T00:00:00+00:00",
        }
        rooms = [
            {"room_id": "a", "name": "A药房", "manager_name": "李四",
             "senior_manager_name": "王五", "is_active": True},
            {"room_id": "b", "name": "B药房", "manager_name": "", "senior_manager_name": "",
             "is_active": True},
        ]
        rows = [
            {"room_id": "a", "kind": "stock", "drug_name": "药X", "spec": "10mg", "unit": "盒",
             "qty": 100.0, "expiry_date": None, "batch_no": None, "payload": {}},
            {"room_id": "a", "kind": "consumption", "drug_name": "药X", "spec": "10mg", "unit": "盒",
             "qty": 35.0, "expiry_date": None, "batch_no": None,
             "payload": {"issue_document": 10.0, "issue_prescription": 20.0, "issue_dispense": 5.0}},
            {"room_id": "b", "kind": "consumption", "drug_name": "药X", "spec": "10mg", "unit": "盒",
             "qty": 80.0, "expiry_date": None, "batch_no": None,
             "payload": {"issue_document": 0.0, "issue_prescription": 80.0, "issue_dispense": 0.0}},
        ]

        def fake_fetch_all(conn, query, params=()):
            if "FROM pharmacy_rooms r" in query:
                return rooms
            if "FROM pharmacy_report_rows" in query:
                return rows
            return []

        original_all = service.fetch_all
        original_one = service.fetch_one
        service.fetch_all = fake_fetch_all
        service.fetch_one = lambda conn, query, params=(): report
        try:
            result = service.build_report_result(_FakeConn(), "r1")
        finally:
            service.fetch_all = original_all
            service.fetch_one = original_one

        items = {(item["room_id"]): item for item in result["items"]}
        self.assertEqual(len(items), 2)
        room_a = items["a"]
        self.assertEqual(room_a["stock_qty"], 100.0)
        self.assertEqual(room_a["consumption_qty"], 35.0)
        self.assertEqual(room_a["level"], "困难")
        self.assertEqual(room_a["owner_name"], "王五")
        self.assertTrue(room_a["slow_moving"], "困难等级（2 个月消耗不完）也属于滞销")
        self.assertIn("需调拨给B药房", room_a["handling"])
        room_b = items["b"]
        self.assertEqual(room_b["level"], "正常")
        self.assertEqual(room_b["owner_name"], "")
        self.assertEqual(room_b["handling"], "")

    def test_slow_moving_and_trace_expiry_rule(self) -> None:
        near = (date.today() + timedelta(days=30)).isoformat()
        report = {"report_id": "r1", "title": "报表", "created_by": "u1", "created_by_name": "",
                  "created_at": "", "updated_at": ""}
        rooms = [
            {"room_id": "a", "name": "A药房", "manager_name": "李四",
             "senior_manager_name": "王五", "is_active": True},
            {"room_id": "b", "name": "B药房", "manager_name": "李四",
             "senior_manager_name": "王五", "is_active": True},
        ]
        rows = [
            {"room_id": "a", "kind": "stock", "drug_name": "药Y", "spec": "5ml", "unit": "支",
             "qty": 50.0, "expiry_date": None, "batch_no": None, "payload": {}},
            {"room_id": "b", "kind": "stock", "drug_name": "药Y", "spec": "5ml", "unit": "支",
             "qty": 20.0, "expiry_date": None, "batch_no": None, "payload": {}},
            # 追溯码行来自“与药房无关”的上传：room_id 为空也必须作用到每个药房的行上。
            {"room_id": None, "kind": "trace", "drug_name": "药Y", "spec": "5ml", "unit": "",
             "qty": 0.0, "expiry_date": near, "batch_no": "P1", "payload": {}},
            {"room_id": None, "kind": "trace", "drug_name": "只在追溯码里出现", "spec": "1g", "unit": "",
             "qty": 0.0, "expiry_date": near, "batch_no": "P2", "payload": {}},
        ]

        def fake_fetch_all(conn, query, params=()):
            if "FROM pharmacy_rooms r" in query:
                return rooms
            if "FROM pharmacy_report_rows" in query:
                return rows
            return []

        original_all = service.fetch_all
        original_one = service.fetch_one
        service.fetch_all = fake_fetch_all
        service.fetch_one = lambda conn, query, params=(): report
        try:
            result = service.build_report_result(_FakeConn(), "r1")
        finally:
            service.fetch_all = original_all
            service.fetch_one = original_one

        self.assertEqual(len(result["items"]), 2, "只有追溯码、没有库存/消耗行的药品不进入报表")
        for item in result["items"]:
            self.assertEqual(item["level"], "临床")
            self.assertEqual(item["owner_name"], "")
            self.assertTrue(item["slow_moving"])
            self.assertEqual(item["batch_no"], "P1")
            self.assertEqual(item["expiry_date"], near)
            self.assertIn("临床", item["consumption_note"])


if __name__ == "__main__":
    unittest.main()
