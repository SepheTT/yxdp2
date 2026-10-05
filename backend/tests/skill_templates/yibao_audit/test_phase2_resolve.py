import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestPhase2Resolve(SkillTestCase):
    def test_comprehensive_when_notice_present(self):
        fixtures.write_notice(self.work)
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["mode"], "comprehensive")
        self.assertTrue(ctx["notice_present"])

    def test_self_audit_when_no_notice(self):  # 向后兼容
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["mode"], "self_audit")

    def test_generic_input_text_is_not_notice(self):
        (self.work / "notice_from_user.txt").write_text("请基于上传材料生成医保申诉要点。", encoding="utf-8")
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertFalse(ctx["notice_present"])
        self.assertEqual(ctx["mode"], "self_audit")

    def test_explicit_runtime_notice_meta_trusts_input_text_channel(self):
        (self.work / "notice_from_user.txt").write_text("患者实际年龄40岁，但开具0~7岁儿童项目。", encoding="utf-8")
        (self.work / "notice_from_user.meta.json").write_text(json.dumps({
            "source": "explicit_input_text",
            "notice_present": True,
        }, ensure_ascii=False), encoding="utf-8")
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertTrue(ctx["notice_present"])
        self.assertEqual(ctx["mode"], "comprehensive")

    def test_non_enc_named_sqlite_is_accepted(self):
        renamed = self.input / "EXP-20260529T102527.168736914Z.sqlite"
        self.enc_path.rename(renamed)
        fixtures.write_notice(self.work, fixtures.DRUG_INDICATION_NOTICE)
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["source_kind"], "structured")
        self.assertEqual(ctx["mode"], "comprehensive")
        self.assertEqual(ctx["enc_db_path"], "/input/EXP-20260529T102527.168736914Z.sqlite")

    def test_invalid_sqlite_error_code(self):
        (self.input / "ENC-IP-BROKEN.sqlite").write_text("not a sqlite file")
        # 删除有效 fixture，使 BROKEN 成为唯一/首选 ENC
        (self.enc_path).unlink()
        import resolve_context
        rc = resolve_context.main()
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx.get("error_code"), "enc_db_unreadable")
        self.assertNotEqual(rc, 0)
