import sys, unittest, sqlite3, tempfile
from pathlib import Path
SCRIPTS = Path(__file__).resolve().parents[4] / "backend/app/data/skill_templates/yibao_appeal/scripts"
sys.path.insert(0, str(SCRIPTS))
import appeal_utils as au

class TestHelpers(unittest.TestCase):
    def test_parse_price_limit_basic(self):
        self.assertEqual(au.parse_price_limit("聊城市限价：240元/次"), 240.0)
    def test_parse_price_limit_decimal(self):
        self.assertEqual(au.parse_price_limit("限价：3.3元/项"), 3.3)
    def test_parse_price_limit_none(self):
        self.assertIsNone(au.parse_price_limit("无限价说明"))
    def test_open_ro_reads(self):
        p = Path(tempfile.mkdtemp()) / "t.sqlite"
        c = sqlite3.connect(p); c.execute("CREATE TABLE x(a)"); c.execute("INSERT INTO x VALUES(7)"); c.commit(); c.close()
        conn = au.open_ro(p)
        self.assertEqual(conn.execute("SELECT a FROM x").fetchone()["a"], 7)

if __name__ == "__main__":
    unittest.main()
