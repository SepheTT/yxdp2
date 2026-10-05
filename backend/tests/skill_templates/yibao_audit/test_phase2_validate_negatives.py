"""负向测试：证明 code review 发现的安全/正确性洞已被堵住。
覆盖 C1（权威 ctx mode）、C2（text 模式越权 section）、I1（申诉点存在/覆盖）、
I2（assemble 渲染所有权威硬反驳）、I3（resolve schema 缺表 clean error）。"""
import sys, json, sqlite3, tempfile, os, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase, SKILL_MODULES  # noqa: E402
from . import fixtures  # noqa: E402


class TestValidateModeNegatives(SkillTestCase):
    """结构化源：payload.mode 不可信，门禁必须用权威 ctx.mode。"""
    def _write(self, payload):
        (self.output / "audit_result.json").write_text(json.dumps(payload, ensure_ascii=False))

    def test_comprehensive_ctx_with_payload_appeal_text_does_not_bypass(self):
        # ctx=comprehensive（有通知），但 payload 谎称 mode=appeal_text 且 findings 为空、未跑通知解析
        # → 不得因 payload.mode 绕过 findings_missing/notice_unparsed，且应报 mode_mismatch
        import resolve_context
        fixtures.write_notice(self.work)
        resolve_context.main()  # ctx.mode == comprehensive
        # 不跑 notice_points → notice_points.json 不存在（0 个争议点）
        self._write({"mode": "appeal_text", "findings": []})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        codes = [e["code"] for e in json.loads((self.work / "validation.json").read_text())["errors"]]
        self.assertIn("mode_mismatch", codes)
        # 门禁按权威 ctx.mode=comprehensive 生效（findings 空 + 通知未解析）
        self.assertIn("findings_missing", codes)
        self.assertIn("notice_unparsed", codes)


class TestValidateTextNegatives(SkillTestCase):
    """文本源（appeal_text）：禁止越权 findings/reconciliation；申诉点存在性/覆盖度。"""
    def setUp(self):
        super().setUp()
        self.enc_path.unlink()
        fixtures.write_case_text(self.input)
        fixtures.write_notice(self.work)
        import resolve_context, text_source, notice_points
        resolve_context.main(); text_source.main(); notice_points.main()
        self._ev = json.loads((self.work / "text_index.json").read_text())["chunks"][0]

    def _all_points(self):
        return [p["point_id"] for p in json.loads((self.work / "notice_points.json").read_text())["points"]]

    def _cover(self, extra=None):
        # 覆盖所有通知点（默认 insufficient_info），extra 覆盖/追加特定 appeal_item
        items = [{"point_id": p, "support_status": "insufficient_info", "evidence": []} for p in self._all_points()]
        return (extra or []) + items

    def test_injected_findings_rejected(self):
        self._write_payload({"mode": "appeal_text", "reconciliation": [],
                             "findings": [{"item_id": "X", "support_status": "confirmed_violation", "evidence": []}],
                             "appeal_items": self._cover()})
        codes = self._run_codes()
        self.assertIn("unauthorized_section_in_text_mode", codes)

    def test_injected_reconciliation_rejected(self):
        self._write_payload({"mode": "appeal_text", "findings": [],
                             "reconciliation": [{"point_id": "P1", "check_id": "P1-x", "reasoning": "捏造"}],
                             "appeal_items": self._cover()})
        codes = self._run_codes()
        self.assertIn("unauthorized_section_in_text_mode", codes)

    def test_unknown_point_id_rejected(self):
        # 申诉点 P999 不在通知争议点中 → appeal_point_unknown
        extra = [{"point_id": "P999", "support_status": "partial_support",
                  "evidence": [{"evidence_id": self._ev["evidence_id"], "excerpt": self._ev["text"][:20]}]}]
        self._write_payload({"mode": "appeal_text", "findings": [], "reconciliation": [],
                             "appeal_items": self._cover(extra)})
        codes = [e["code"] for e in self._run()]
        self.assertIn("appeal_point_unknown", codes)

    def test_dropped_point_uncovered(self):
        # 丢掉一个真实通知点的申诉 → appeal_point_uncovered
        pts = self._all_points()
        dropped = pts[0]
        items = [{"point_id": p, "support_status": "insufficient_info", "evidence": []} for p in pts if p != dropped]
        self._write_payload({"mode": "appeal_text", "findings": [], "reconciliation": [], "appeal_items": items})
        errs = self._run()
        self.assertTrue(any(e["code"] == "appeal_point_uncovered" and e["point_id"] == dropped for e in errs))

    # helpers
    def _write_payload(self, payload):
        (self.output / "audit_result.json").write_text(json.dumps(payload, ensure_ascii=False))

    def _run(self):
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        return json.loads((self.work / "validation.json").read_text())["errors"]

    def _run_codes(self):
        return [e["code"] for e in self._run()]


class TestAssembleRendersAllAuthoritative(SkillTestCase):
    """I2：assemble 必须渲染所有权威硬反驳，即便模型未引用。"""
    def test_unreferenced_authoritative_discrepancy_still_rendered(self):
        (self.work / "audit_context.json").write_text(json.dumps(
            {"source_kind": "structured", "mode": "comprehensive"}, ensure_ascii=False))
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        # 权威对账有一条 discrepancy check（P2-existence），但模型 reconciliation 完全没引用它
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [
            {"point_id": "P2", "check_id": "P2-existence", "check_type": "existence", "discrepancy": True,
             "status": "valid", "claimed_mi_code": "ZZ-NOTEXIST", "actual_mi_code": None,
             "absence_checked": True, "db_proof": "fee_item WHERE mi_code='ZZ-NOTEXIST' → 0 行",
             "detail": "认定项目不存在"}]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps(
            {"mode": "comprehensive", "findings": [], "appeal_items": [], "reconciliation": []}, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        # 即便模型未引用，该权威反驳的事实仍出现在报告里
        self.assertIn("ZZ-NOTEXIST", rep)  # 通知主张（claimed_mi_code）
        self.assertIn("0 行", rep)         # 缺失证明（db_proof）
        self.assertIn("| P2 |", rep)       # 对账行通知点列


class TestResolveSchemaNegatives(SkillTestCase):
    """I3：缺 patient 表 → enc_db_schema_unexpected（clean error，非后续 OperationalError）。
    覆盖 setUp 以构造一个缺 patient/evidence_chunk 的 sqlite（默认 fixture 表齐全）。"""
    def setUp(self):
        # 独立临时目录：自建一个仅有 encounter+fee_item（缺 patient）的 sqlite
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        self.input, self.work, self.output = (self.tmp / d for d in ("input", "work", "output"))
        for d in (self.input, self.work, self.output):
            d.mkdir()
        enc = self.input / "ENC-IP-NOPATIENT.sqlite"
        c = sqlite3.connect(enc)
        c.executescript("CREATE TABLE encounter(encounter_id TEXT); "
                        "CREATE TABLE fee_item(fee_item_id TEXT);")  # 缺 patient + evidence_chunk
        c.commit(); c.close()
        self.rule_path = self.tmp / "rule_fixture.db"
        fixtures.build_rules(self.rule_path)
        os.environ.update({
            "APPEAL_INPUT_DIR": str(self.input), "APPEAL_WORK_DIR": str(self.work),
            "APPEAL_OUTPUT_DIR": str(self.output), "APPEAL_RULE_DB": str(self.rule_path),
            "APPEAL_REGION": "371500",
        })
        for m in SKILL_MODULES:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_patient_table_clean_error(self):
        import resolve_context
        rc = resolve_context.main()
        self.assertNotEqual(rc, 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx.get("error_code"), "enc_db_schema_unexpected")
        self.assertEqual(ctx.get("source_kind"), "invalid")
