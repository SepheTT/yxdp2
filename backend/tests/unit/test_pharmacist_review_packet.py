"""Standalone synthetic packet tests. No app imports, .env, DB or models."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/dev/pharmacist_review_packet.py"
spec = importlib.util.spec_from_file_location("pharmacist_review_packet", SCRIPT)
packet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packet)


def l7_report(count=1):
    return {
        "record_evidence_status": "partial", "basis_status": "verified",
        "clinical_review_status": "pending_pharmacist_review", "analysis_completion": "partial",
        "facts": [{"fact_id": "F1", "assertion": "合成事实 <script>alert(1)</script>",
                   "record_evidence_status": "verified", "record_refs": [{"page_no": 2,
                   "excerpt": "合成病历原文 & 引号", "quality": {"page_grade": "synthetic"}}]},
                  {"fact_id": "F2", "assertion": "未关联的合成事实", "record_refs": []}],
        "issues": [{"issue_id": f"I{i+1}", "problem": f"合成问题 {i+1} {{fact:F1}}",
                    "trigger": "合成触发", "reasoning": "合成推理 {basis:B1}",
                    "recommendation": "合成建议", "fact_ids": ["F1"],
                    "record_evidence_status": "partial", "basis_status": "verified",
                    "prose_check": "unreferenced_mentions", "unreferenced_mentions": [
                        {"field": "trigger", "start": 0, "end": 2}],
                    "basis_refs": [{"source_ref": "B1", "document_name": "合成指南",
                                    "page_no": 8, "excerpt": "合成指南原文"}]}
                   for i in range(count)],
        "ledger": [{"entry_id": "D1", "name": "合成药A", "verdict": "issue:I1", "reason": "关联问题"},
                   {"entry_id": "D2", "name": "合成药B", "verdict": "not_checked", "reason": "合成未检查原因"},
                   {"entry_id": "D3", "name": "合成溶媒", "verdict": "not_applicable",
                    "reason": "合成不适用原因", "category_code": "solvent"}],
        "ledger_status": "complete", "ledger_missing_entries": [{"entry_id": "D4", "name": "合成缺失"}],
        "gaps": [{"code": "synthetic_gap", "detail": "合成缺口", "fact_ids": ["F1"]}],
        "material_coverage": {"pending_count": 2, "blocks": [{"gaps": [{"code": "synthetic_block_gap"}]}]}}


def ppi_fixture(count=60):
    labels = {"items": [{"序号": n, "判定": "合理", "理由": f"合成Claude理由{n}"}
                        for n in range(1, count+1)]}
    rows = []
    for n in range(1, count+1):
        item = {"item_key": f"synthetic-{n}", "fields": {"serial": str(n),
                "prescription_id": f"{n:04d}"}, "ppi_medication_ids": ["synthetic-drug"], "gaps": []}
        check = {"check_key": "dose", "verdict": "不合理" if n == 60 else "合理",
                 "reason": f"合成工作流理由{n}", "recommendation": "合成工作流建议",
                 "gap_reasons": ["合成检查缺口"], "basis": [{"document_name": "合成指南",
                 "document_id": "synthetic-document", "page_no": 9, "quote": "合成指南原文"}]}
        result = {"verdict": check["verdict"], "execution_status": "succeeded", "checks": [check]}
        rows.append({"profile": packet.PROFILE, "item_key": item["item_key"], "item_index": 60-n,
                     "status": "success", "frozen_input_json": json.dumps(item),
                     "result_json": json.dumps({"result": result}), "error_code": None})
    return labels, rows


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="synthetic-tests-")
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name).resolve()
        root_patch = patch.object(packet, "OUTPUT_ROOT", self.directory)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_more_issues_and_tie_later(self):
        runs = [{"run_id": "synthetic-1", "report": l7_report(2)},
                {"run_id": "synthetic-2", "report": l7_report(1)}]
        self.assertEqual(packet.select_l7(runs)[0]["run_id"], "synthetic-1")
        runs[1]["report"] = l7_report(2)
        primary, secondary = packet.select_l7(runs)
        self.assertEqual(primary["run_id"], "synthetic-2")
        self.assertEqual(secondary[0]["run_id"], "synthetic-1")

    def test_l7_content_escape_refs_groups_gaps_and_review(self):
        primary = {"run_id": "synthetic-primary", "report": l7_report()}
        html, rows = packet.l7_html("合成样本", primary, [{"run_id": "synthetic-second", "report": l7_report(0)}])
        for expected in ["synthetic-second", "问题点", "触发条件", "推理链路", "建议",
                         "合成病历原文 &amp; 引号", "合成指南", "第8页", "合成指南原文",
                         "合成未检查原因", "合成不适用原因", "合成缺口", "synthetic_block_gap",
                         "未关联的合成事实", "同意", "不同意", "部分同意", "【未核实】", "评论"]:
            self.assertIn(expected, html)
        self.assertLess(html.index("未检查（含原因）"), html.index("不适用（单列）"))
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotRegex(html, r'<(?:script|link|img|iframe)\b|\bsrc=')
        self.assertIn("@media print", html)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]), 6)
        self.assertEqual(rows[0][-2:], ["", ""])
        self.assertIn("病历原文部分核对", rows[0][3])
        self.assert_readable_output(html, rows)

    def assert_readable_output(self, html, rows):
        for output in (html, json.dumps(rows, ensure_ascii=False)):
            self.assertNotRegex(output, r'\[(?:m_|source:|fact:|basis:)')
            self.assertNotRegex(output, r'\{(?:fact|basis):')
            self.assertNotRegex(output, r'\bm_[a-f0-9]{16,}\b')
            for code in packet.STATUS_LABELS:
                self.assertNotRegex(output, rf'(?<!\w){re.escape(code)}(?!\w)')
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), "duplicate anchor")
        for target in re.findall(r'href="#([^"]+)"', html):
            self.assertIn(target, ids, "dangling citation link")

    def test_l7_legacy_tokens_link_deduplicated_excerpts_without_inline_expansion(self):
        report = l7_report()
        report["facts"][0]["fact_id"] = "m_synthetic"
        duplicate = dict(report["facts"][0], fact_id="m_duplicate", record_evidence_status="partial")
        report["facts"].append(duplicate)
        issue = report["issues"][0]
        issue.update(problem="合成问题 {fact:m_synthetic}",
                     trigger="重复 [m_synthetic] [fact:m_synthetic] {fact:m_duplicate} [m_synthetic]",
                     reasoning="依据 [source:B1] [basis:B1] {basis:B1}",
                     recommendation="合成建议 [m_duplicate]", fact_ids=["m_synthetic", "m_duplicate", "m_synthetic"],
                     basis_status="source_verified", prose_check="matched")
        issue["basis_refs"].append(dict(issue["basis_refs"][0], source_ref="B2"))
        report["gaps"][0]["fact_ids"] = ["m_synthetic"]
        report["material_coverage"]["status"] = "unverified"
        html, rows = packet.l7_html("合成", {"run_id": "synthetic-primary", "report": report}, [])
        self.assert_readable_output(html, rows)
        self.assertIn('[原文1]</a>', html)
        self.assertIn('[指南1]</a>', html)
        self.assertNotIn('id="issue-1-fact-2"', html)
        self.assertNotIn('id="issue-1-basis-2"', html)
        self.assertEqual(html.count("合成病历原文 &amp; 引号"), 1)
        self.assertEqual(html.count("合成指南原文"), 1)
        inline = "".join(re.findall(r'<dd>(.*?)</dd>', html, re.S))
        self.assertNotIn("合成病历原文", inline)
        self.assertNotIn("合成指南原文", inline)
        self.assertNotIn("合成事实", inline)
        self.assertIn("病历原文已核对", html)
        self.assertIn("病历原文部分核对", html)
        self.assertIn("指南出处已核对", html)
        self.assertIn("正文引用已匹配", html)
        self.assertIn("待药师审核", html)

    def test_l7_same_quote_different_source_or_page_keeps_distinct_notes(self):
        report = l7_report()
        first = report["facts"][0]["record_refs"][0]
        first["document_id"] = "synthetic-doc-1"
        report["facts"][0]["record_refs"] += [dict(first, page_no=3), dict(first, document_id="synthetic-doc-2")]
        html, rows = packet.l7_html("合成", {"run_id": "synthetic", "report": report}, [])
        self.assert_readable_output(html, rows)
        for n in range(1, 4):
            self.assertIn(f'id="issue-1-fact-{n}"', html)
        self.assertEqual(html.count("合成病历原文 &amp; 引号"), 3)

    def test_l7_appendices_closed_print_expansion_and_run_ids_footer_only(self):
        html, rows = packet.l7_html("合成", {"run_id": "synthetic-primary", "report": l7_report()},
                                   [{"run_id": "synthetic-secondary", "report": l7_report(0)}])
        self.assert_readable_output(html, rows)
        # Appendix sections only; per-source technical folds carry class="status".
        details = [a for a in re.findall(r'<details\b([^>]*)>', html) if 'class="status"' not in a]
        self.assertEqual(len(details), 3)
        self.assertTrue(all(not re.search(r'\bopen\b', attrs) for attrs in details))
        self.assertLess(html.index('class="issue"'), html.index('<details'))
        before_footer, footer = html.split('<footer class="technical">')
        self.assertNotIn("synthetic-primary", before_footer)
        self.assertNotIn("synthetic-secondary", before_footer)
        self.assertIn("技术信息", footer)
        self.assertIn("synthetic-primary", footer)
        self.assertIn("synthetic-secondary", footer)
        print_css = html.split("@media print", 1)[1].split("</style>", 1)[0]
        self.assertIn("details::details-content", print_css)
        self.assertIn("content-visibility:visible!important", print_css)

    def test_l7_missing_legacy_refs_have_linked_chinese_warnings(self):
        report = l7_report()
        report["issues"][0].update(trigger="[m_absent] [fact:absent]", reasoning="[source:absent] [basis:absent]")
        html, rows = packet.l7_html("合成", {"run_id": "synthetic", "report": report}, [])
        self.assert_readable_output(html, rows)
        self.assertIn("事实缺失", html)
        self.assertIn("依据引用缺失", html)
        self.assertNotIn("m_absent", html)

    def test_unverified_offset_inside_token_preserves_reference(self):
        report = l7_report()
        issue = report["issues"][0]
        issue.update(trigger="{fact:F1} [source:B1]", unreferenced_mentions=[
            {"field": "trigger", "start": 3, "end": 5},
            {"field": "trigger", "start": 12, "end": 14}])
        html, rows = packet.l7_html("合成", {"run_id": "synthetic", "report": report}, [])
        self.assert_readable_output(html, rows)
        self.assertNotIn("事实缺失", html)
        self.assertNotIn("依据引用缺失", html)
        self.assertNotIn('id="issue-1-fact-2"', html)
        self.assertNotIn('id="issue-1-basis-2"', html)
        trigger = re.search(r'<dt>触发条件</dt><dd>(.*?)</dd>', html).group(1)
        self.assertEqual(trigger.count("【未核实】"), 2)
        self.assertIn('[原文1]</a>', trigger)
        self.assertIn('[指南1]</a>', trigger)

    def test_nested_gap_item_id_uses_readable_fact_link(self):
        report = l7_report()
        identity = "m_0123456789abcdef01234567"
        report["facts"][0]["fact_id"] = identity
        report["issues"][0].update(fact_ids=[identity], problem=f"合成问题 {{fact:{identity}}}")
        report["gaps"][0]["fact_ids"] = [identity]
        report["material_coverage"]["blocks"][0]["gaps"][0]["item_id"] = identity
        html, rows = packet.l7_html("合成", {"run_id": "synthetic", "report": report}, [])
        self.assert_readable_output(html, rows)
        self.assertNotIn(identity, html)
        self.assertIn('href="#appendix-fact-1">[原文1]</a>', html)

    def test_l7_missing_basis_and_fact_visible_not_invented(self):
        report = l7_report()
        report["issues"][0].update(basis_refs=[], fact_ids=["missing"])
        html, _ = packet.l7_html("合成", {"run_id": "synthetic", "report": report}, [])
        self.assertIn("指南引用未提供", html)
        self.assertIn("事实缺失", html)
        self.assertIn("依据引用缺失", html)

    def test_zero_issues_keeps_ledger_and_gaps(self):
        html, rows = packet.l7_html("合成", {"run_id": "synthetic", "report": l7_report(0)}, [])
        self.assertEqual(rows, [])
        self.assertIn("无问题条目", html)
        self.assertIn("合成未检查原因", html)
        self.assertIn("合成缺口", html)

    def test_l7_loader_parameterized_queries_and_exact_two_runs(self):
        runlist = self.directory / "runs.txt"
        runlist.write_text("synthetic-r1 synthetic-run-1\nsynthetic-r2 synthetic-run-2\n")

        class Connection:
            calls = []
            def execute(self, sql, params):
                self.calls.append((sql, params))
                return self
            def fetchone(self):
                return {"output_object_json": json.dumps(l7_report())}
        conn = Connection()
        grouped = packet.load_l7(conn, runlist)
        self.assertEqual(len(grouped["synthetic"]), 2)
        self.assertEqual(len(conn.calls), 2)
        for sql, params in conn.calls:
            self.assertTrue(sql.startswith("SELECT output_object_json"))
            self.assertIn("%s", sql)
            self.assertNotIn(params[0], sql)
        runlist.write_text("synthetic synthetic-run-1\n")
        with self.assertRaisesRegex(packet.PacketError, "two_runs"):
            packet.load_l7(conn, runlist)

    def test_readonly_connection_and_transaction_without_app_import(self):
        import psycopg
        calls = []

        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def transaction(self): return contextlib.nullcontext()
            def execute(self, sql):
                calls.append(sql)
                return self
            def fetchone(self): return {"default_transaction_read_only": "on"}
        with patch.object(psycopg, "connect", return_value=Connection()) as connect:
            with packet.read_database(): pass
        self.assertEqual(connect.call_args.kwargs["options"], "-c default_transaction_read_only=on")
        self.assertIn("SET default_transaction_read_only=on", calls)
        self.assertIn("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY", calls)

    def test_ppi_serial_join_ignores_item_index_and_sorts_disagreements(self):
        labels, ledger = ppi_fixture()
        compared = packet.compare_ppi(labels, list(reversed(ledger)))
        self.assertEqual(len(compared), 60)
        self.assertEqual(compared[0]["serial"], 60)
        self.assertEqual(compared[0]["row"][2], "分歧")
        self.assertIn("合成Claude理由60", compared[0]["row"][4])
        self.assertIn("合成工作流理由60", compared[0]["row"][6])
        self.assertIn("剂量（不合理）", compared[0]["row"][6])
        self.assertIn("合成指南；第9页", compared[0]["row"][7])
        self.assertIn("合成检查缺口", compared[0]["row"][6])
        self.assertIn("合成工作流理由60", compared[0]["row"][11])
        self.assertEqual(compared[-1]["row"][6], "无")
        self.assertIn("剂量", compared[-1]["row"][8])
        html = packet.ppi_html(compared, "synthetic-fixture", synthetic=True)
        self.assertIn("合成测试数据", html)
        self.assertIn("Claude（暂定）", html)
        self.assertEqual(html.count('class="review"'), 60)

    def test_ppi_missing_failed_pending_skipped_and_saved_precedence(self):
        labels, ledger = ppi_fixture()
        ledger = ledger[1:]
        ledger[0].update(result_json=None, status="failed", error_code="synthetic_error")
        ledger[1].update(result_json=None, status="running")
        prescription = json.loads(ledger[2]["frozen_input_json"])
        prescription["ppi_medication_ids"] = []
        ledger[2].update(result_json=None, frozen_input_json=json.dumps(prescription))
        ledger[3]["status"] = "running"  # A saved canonical result still counts.
        rows = {i["serial"]: i["row"] for i in packet.compare_ppi(labels, ledger)}
        self.assertEqual(rows[1][5], "缺少工作流条目")
        self.assertEqual(rows[2][5], "技术失败")
        self.assertIn("synthetic_error", rows[2][6])
        self.assertEqual(rows[3][2], "待比较")
        self.assertEqual(rows[4][5], "不适用（无PPI）")
        self.assertEqual(rows[5][5], "合理")

    def test_ppi_rejects_ambiguous_incomplete_or_foreign_identity(self):
        labels, ledger = ppi_fixture()
        cases = [({"items": labels["items"][:-1]}, ledger),
                 ({"items": labels["items"] + [labels["items"][0]]}, ledger),
                 (labels, ledger + [ledger[0]])]
        for bad_labels, bad_ledger in cases:
            with self.subTest(), self.assertRaises(packet.PacketError):
                packet.compare_ppi(bad_labels, bad_ledger)
        for mutation in [{"profile": "other"}, {"item_key": "wrong"},
                         {"frozen_input_json": json.dumps({"fields": {}})}]:
            bad = [dict(row) for row in ledger]
            bad[0].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(packet.PacketError):
                packet.compare_ppi(labels, bad)

    def test_ppi_loader_scopes_parent_and_profile(self):
        from unittest.mock import MagicMock
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [{"synthetic": True}]
        packet.load_ppi(conn, "synthetic-parent")
        sql, params = conn.execute.call_args.args
        self.assertTrue(sql.lstrip().startswith("SELECT"))
        self.assertIn("parent_run_id=%s AND profile=%s", sql)
        self.assertEqual(params, ("synthetic-parent", packet.PROFILE))

    def test_private_output_rejects_repo_and_symlink_escape(self):
        with self.assertRaises(packet.PacketError):
            packet.private_path(SCRIPT.parent / "patient.html")
        with self.assertRaises(packet.PacketError):
            packet.private_path(self.directory / "../../escape.html")
        link = self.directory / "escape"
        link.symlink_to(SCRIPT.parent, target_is_directory=True)
        with self.assertRaises(packet.PacketError):
            packet.write_private(link / "patient.html", "synthetic")
        safe = self.directory / "synthetic.html"
        packet.write_private(safe, "synthetic")
        self.assertEqual(stat.S_IMODE(safe.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            packet.write_private(safe, "replacement")

    def test_cli_suppresses_exception_and_fixture_content(self):
        fixture = self.directory / "invalid.json"
        fixture.write_text('SYNTHETIC_SECRET_CONTENT invalid json')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = packet.main(["ppi", "--labels", str(fixture), "--fixture", str(fixture)])
        self.assertEqual(status, 1)
        self.assertNotIn("SYNTHETIC_SECRET_CONTENT", output.getvalue())
        self.assertEqual(json.loads(output.getvalue()), {"counts": {"errors": 1}, "output_paths": []})

    def test_cli_fixture_never_connects_database_and_prints_only_counts_paths(self):
        labels, ledger = ppi_fixture()
        labels_path, fixture_path = self.directory / "labels.json", self.directory / "fixture.json"
        packet.write_private(labels_path, json.dumps(labels))
        packet.write_private(fixture_path, json.dumps({"synthetic": True, "items": ledger}))
        output = io.StringIO()
        with patch.object(packet, "read_database", side_effect=AssertionError("DB forbidden")), \
             patch.object(packet, "write_workbook"), contextlib.redirect_stdout(output):
            status = packet.main(["ppi", "--labels", str(labels_path), "--fixture", str(fixture_path),
                                  "--output-dir", str(self.directory)])
        self.assertEqual(status, 0)
        summary = json.loads(output.getvalue())
        self.assertEqual(set(summary), {"counts", "output_paths"})
        self.assertEqual(summary["counts"]["prescriptions"], 60)
        self.assertEqual(summary["counts"]["分歧"], 1)
        self.assertNotIn("合成Claude理由", output.getvalue())
        html = Path(summary["output_paths"][0]).read_text()
        self.assertIn("合成测试数据", html)

    def test_l7_loader_rejects_cross_record_pair(self):
        from unittest.mock import MagicMock
        runlist = self.directory / "runs.txt"
        runlist.write_text("synthetic-r1 run1\nsynthetic-r2 run2\n")
        reports = [l7_report(), l7_report()]
        reports[0]["encounter_ref"] = {"encounter_id": "synthetic-one"}
        reports[1]["encounter_ref"] = {"encounter_id": "synthetic-two"}
        conn = MagicMock()
        conn.execute.return_value.fetchone.side_effect = [{"output_object_json": r} for r in reports]
        with self.assertRaisesRegex(packet.PacketError, "identity_mismatch"):
            packet.load_l7(conn, runlist)

    def test_workbooks_have_same_rows_blank_reviews_validation_and_no_formulas(self):
        from openpyxl import load_workbook
        grouped = {"合成样本": [{"run_id": "synthetic-1", "report": l7_report(0)},
                              {"run_id": "synthetic-2", "report": l7_report(1)}]}
        counts, paths = packet.generate_l7(grouped, self.directory)
        self.assertEqual(counts["issues"], 1)
        book = load_workbook(paths[-1])
        sheet = book.active
        self.assertEqual([c.value for c in sheet[1]], packet.L7_HEADERS)
        self.assertEqual(sheet.max_row, 2)
        self.assertEqual(sheet["B2"].value, "I1")
        self.assertIsNone(sheet["E2"].value)
        self.assertIsNone(sheet["F2"].value)
        self.assertEqual(sheet.freeze_panes, "C2")
        self.assertFalse(sheet.sheet_view.showGridLines)
        self.assertIn('同意', sheet.data_validations.dataValidation[0].formula1)
        book.close()
        labels, ledger = ppi_fixture()
        compared = packet.compare_ppi(labels, ledger)
        compared[0]["row"][4] = "=SYNTHETIC()"
        path = self.directory / "ppi.xlsx"
        packet.write_workbook(path, packet.PPI_HEADERS, [i["row"] for i in compared], "合成比较")
        book = load_workbook(path)
        sheet = book.active
        self.assertEqual(sheet.max_row, 61)
        self.assertEqual(sheet["A2"].value, 60)
        self.assertEqual(sheet["B2"].value, "0060")
        # Artifact Tool exports the apostrophe as Excel's quote prefix; the
        # logical string remains unchanged and must never become a formula.
        self.assertEqual(sheet["E2"].value, "=SYNTHETIC()")
        self.assertEqual(sheet["E2"].data_type, "s")
        self.assertEqual(sheet['M1'].value, '关键依据缺失')
        self.assertEqual(sheet['N1'].value, '同类处方结论不一致')
        self.assertIsNone(sheet["O2"].value)  # 药师意见 starts blank
        self.assertEqual(sheet.auto_filter.ref, "A1:P61")
        for row in sheet:
            for cell in row:
                self.assertNotEqual(cell.data_type, "f")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        book.close()

    def test_long_excel_text_soft_truncates_and_links_full_html(self):
        value = packet.excel_text("synthetic" * 5000)
        self.assertLessEqual(len(value), 32767)
        self.assertTrue(value.endswith('（已截断；完整内容见HTML复核包）'))
        self.assertLessEqual(len(packet.excel_text('=' + 'synthetic'*5000)),32767)


if __name__ == "__main__":
    unittest.main()
