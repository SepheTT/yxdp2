import sys, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from . import fixtures
import tempfile

class TestFixtures(unittest.TestCase):
    def test_build_enc_has_cases(self):
        p = Path(tempfile.mkdtemp()) / "enc.sqlite"
        fixtures.build_enc(p)
        import sqlite3
        conn = sqlite3.connect(p); conn.row_factory = sqlite3.Row
        codes = {r["mi_code"] for r in conn.execute("SELECT DISTINCT mi_code FROM fee_item")}
        self.assertSetEqual(codes, {"P-OK", "P-OVER", "G-FEM", "R-DUP", "C-CLIN", "P-MULTI", "A-CHILD", "S-ADDON"})
        self.assertEqual(conn.execute("SELECT COUNT(*) c FROM fee_item WHERE mi_code='R-DUP'").fetchone()["c"], 3)

    def test_build_rules_has_duplicate_and_sibling_rules(self):
        p = Path(tempfile.mkdtemp()) / "rule.db"
        fixtures.build_rules(p)
        import sqlite3
        conn = sqlite3.connect(p)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM medical_item WHERE item_code='P-OK'").fetchone()[0], 2)
        # P-MULTI 有两条同类限价兄弟规则（阈值 4 与 8.4）
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM medical_item_rule WHERE medical_item_code='P-MULTI' "
            "AND violation_type='医疗服务项目限定单价收费'").fetchone()[0], 2)

if __name__ == "__main__":
    unittest.main()
