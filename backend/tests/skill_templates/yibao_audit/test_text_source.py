import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestTextSource(SkillTestCase):
    def _make_text_only(self):
        self.enc_path.unlink()                       # 移除结构化源
        fixtures.write_case_text(self.input)         # 放入已解析病历文本
        fixtures.write_notice(self.work)

    def test_resolve_text_mode(self):
        self._make_text_only()
        for m in ("resolve_context", "text_source"): sys.modules.pop(m, None)
        import resolve_context
        resolve_context.main()
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["source_kind"], "text")
        self.assertEqual(ctx["mode"], "appeal_text")
        self.assertFalse(ctx["capabilities"]["deterministic_eval"])

    def test_text_index_search(self):
        self._make_text_only()
        import text_source
        self.assertEqual(text_source.main(), 0)
        idx = json.loads((self.work / "text_index.json").read_text())["chunks"]
        hits = text_source.search(idx, ["重复收费项目"])
        self.assertTrue(hits and hits[0]["evidence_id"].startswith("TXT-"))
