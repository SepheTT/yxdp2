# test_real_data_sanity.py  —— 指向本地 docs/yibao（不提交），缺失则 skip
import os, sys, json, shutil, tempfile, unittest
from pathlib import Path
REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / "backend/app/data/skill_templates/yibao_appeal/scripts"
ENC = REPO / "docs/yibao/ENC-IP-ZY0010000016511.sqlite"
RULE = REPO / "docs/yibao/rule_export.db"
sys.path.insert(0, str(SCRIPTS))


@unittest.skipUnless(ENC.exists() and RULE.exists(), "本地真实数据缺失，跳过 sanity")
class TestRealDataSanity(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("input", "work", "output"):
            (self.tmp / d).mkdir()
        shutil.copy(ENC, self.tmp / "input" / ENC.name)
        os.environ.update({"APPEAL_INPUT_DIR": str(self.tmp/"input"), "APPEAL_WORK_DIR": str(self.tmp/"work"),
                           "APPEAL_OUTPUT_DIR": str(self.tmp/"output"), "APPEAL_RULE_DB": str(RULE), "APPEAL_REGION": "371500"})
        for m in ["appeal_utils","patient_db","rule_db","resolve_context","match_rules","evaluate_deterministic"]:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._env); shutil.rmtree(self.tmp, ignore_errors=True)

    def test_caixin_compliant_and_daily_count(self):
        import appeal_utils, patient_db, resolve_context, match_rules, evaluate_deterministic
        resolve_context.main(); match_rules.main(); evaluate_deterministic.main()
        conn = appeal_utils.open_ro(ENC)
        self.assertEqual(patient_db.daily_count(conn, "120300001").get("2026-03-31"), 24)  # 非 48
        data = json.loads((self.tmp/"work"/"evaluations.json").read_text())
        evs = {(it["mi_code"], e["violation_type"]): e for it in data["items"] for e in it["evaluations"]}
        self.assertEqual(evs[("012302030020000", "医疗服务项目限定单价收费")]["status"], "compliant")
