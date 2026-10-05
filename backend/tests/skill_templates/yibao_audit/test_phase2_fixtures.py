import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestPhase2Fixtures(SkillTestCase):
    def test_notice_text_present(self):
        self.assertIn("R-DUP", fixtures.NOTICE_TEXT)
        self.assertIn("CT平扫", fixtures.NOTICE_TEXT)

    def test_write_notice(self):
        fixtures.write_notice(self.work)
        self.assertTrue((self.work / "notice_from_user.txt").exists())

    def test_count_lines(self):
        import appeal_utils as au, patient_db
        conn = au.open_ro(self.enc_path)
        self.assertEqual(patient_db.count_lines(conn, "R-DUP", "2026-03-29"), 3)
        self.assertEqual(patient_db.count_lines(conn, "R-DUP"), 3)
        self.assertEqual(patient_db.count_lines(conn, "NOPE"), 0)

    def test_fee_item_ids(self):
        import appeal_utils as au, patient_db
        conn = au.open_ro(self.enc_path)
        self.assertEqual(patient_db.fee_item_ids(conn, "R-DUP", "2026-03-29"), ["F4a", "F4b", "F4c"])
        self.assertEqual(patient_db.fee_item_ids(conn, "NOPE"), [])
