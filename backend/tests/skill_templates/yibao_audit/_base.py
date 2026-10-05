import os, sys, shutil, tempfile
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[4]
SCRIPTS = REPO / "backend/app/data/skill_templates/yibao_appeal/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from . import fixtures  # noqa: E402  (backend/tests/skill_templates/yibao_audit/fixtures.py 同目录)

SKILL_MODULES = ["appeal_utils", "patient_db", "rule_db", "resolve_context",
                 "match_rules", "evaluate_deterministic", "collect_evidence",
                 "validate_result", "assemble_self_audit_report",
                 "notice_points", "reconcile", "text_source", "simulate_appeal",
                 "assemble_external_result", "assemble_comprehensive_report"]


class SkillTestCase(unittest.TestCase):
    """每个测试用临时 /input /work /output + 脱敏 fixture，setUp 还原 env 与模块。"""
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp())
        self.input, self.work, self.output = (self.tmp / d for d in ("input", "work", "output"))
        for d in (self.input, self.work, self.output):
            d.mkdir()
        self.enc_path = self.input / "ENC-IP-FIXTURE0001.sqlite"
        self.rule_path = self.tmp / "rule_fixture.db"
        fixtures.build_enc(self.enc_path)
        fixtures.build_rules(self.rule_path)
        os.environ.update({
            "APPEAL_INPUT_DIR": str(self.input),
            "APPEAL_WORK_DIR": str(self.work),
            "APPEAL_OUTPUT_DIR": str(self.output),
            "APPEAL_RULE_DB": str(self.rule_path),
            "APPEAL_REGION": "371500",
        })
        for m in SKILL_MODULES:
            sys.modules.pop(m, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)
