import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase

class TestResolveContext(SkillTestCase):
    def test_structured_self_audit(self):
        import resolve_context
        self.assertEqual(resolve_context.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["source_kind"], "structured")
        self.assertEqual(ctx["mode"], "self_audit")
        self.assertEqual(ctx["encounter_id"], "ENC-IP-FIXTURE0001")
        self.assertEqual(ctx["region"], "371500")
        self.assertEqual(ctx["demographics"]["gender"], "男")
        self.assertTrue(ctx["capabilities"]["deterministic_eval"])
