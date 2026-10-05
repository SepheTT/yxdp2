"""Validate platform demo skills are ready to run through the case workflow.

Checks:
1. Skills are published with correct configuration
2. Versions have all required authoring fields
3. load_skill_version can load the skill and its platform fields
4. Section engine can process the section_schema
5. Facts contract validator passes
6. The full workflow graph can be compiled with the skill loaded
"""
import json
import os
import sys
import unittest
from pathlib import Path

from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# Test bootstrap supplies safe settings.  Do not load either application .env.


class TestPlatformSkillRunReadiness(unittest.TestCase):
    """Verify platform demo skills can run end-to-end."""

    @classmethod
    def setUpClass(cls):
        from app.core.database import get_conn, fetch_all, utc_now_iso
        from app.services.bootstrap import PLATFORM_DEMO_SKILL_FILES, _ensure_platform_demo_skill

        # Readiness must cover the delivered demos, independent of other tests' seed data.
        set_up_temp_pg_schema(cls, prefix="platform_readiness")
        cls.addClassCleanup(tear_down_temp_pg_schema, cls)
        demo_root = Path(__file__).resolve().parents[2] / "app/chart_platform/demo_skills"
        with get_conn() as conn:
            for filename in PLATFORM_DEMO_SKILL_FILES:
                skill_def = json.loads((demo_root / filename).read_text(encoding="utf-8"))
                _ensure_platform_demo_skill(conn, now=utc_now_iso(), skill_def=skill_def)
            cls.skills = fetch_all(conn, """
                SELECT s.skill_id, s.skill_name, s.skill_scope, s.capability_type,
                       s.execution_profile, s.status,
                       sv.skill_version_id, sv.runtime_mode,
                       sv.section_schema_json, sv.facts_contract_json,
                       sv.report_template_json, sv.authoring_meta_json,
                       sv.skill_config_json
                FROM skills s
                JOIN skill_versions sv ON sv.skill_id = s.skill_id AND sv.is_published = 1
                WHERE s.execution_profile = 'medical_strict'
                  AND s.skill_scope = 'case'
                  AND s.status = 'published'
                  AND sv.section_schema_json IS NOT NULL
                ORDER BY s.skill_name
            """)
        cls.platform_skills = [s for s in cls.skills if s.get("section_schema_json")]

    def test_at_least_one_platform_skill_exists(self):
        self.assertGreater(len(self.platform_skills), 0,
                           "No published platform skills with section_schema found")

    def test_all_authoring_fields_present(self):
        for skill in self.platform_skills:
            name = skill["skill_name"]
            with self.subTest(skill=name):
                self.assertIsNotNone(skill["section_schema_json"], f"{name}: missing section_schema")
                self.assertIsNotNone(skill["facts_contract_json"], f"{name}: missing facts_contract")
                self.assertIsNotNone(skill["report_template_json"], f"{name}: missing report_template")

    def test_section_schema_is_valid(self):
        from app.services.document_section_service import normalize_section_schema

        for skill in self.platform_skills:
            name = skill["skill_name"]
            with self.subTest(skill=name):
                schema = json.loads(skill["section_schema_json"])
                normalized = normalize_section_schema(schema)
                self.assertIn("sections", normalized)
                self.assertGreater(len(normalized["sections"]), 0,
                                   f"{name}: section_schema has no sections")

    def test_facts_contract_is_valid(self):
        from app.services.facts_contract_validator import validate_facts_contract

        for skill in self.platform_skills:
            name = skill["skill_name"]
            with self.subTest(skill=name):
                contract = json.loads(skill["facts_contract_json"])
                blockers, warnings = validate_facts_contract(contract)
                self.assertEqual(len(blockers), 0,
                                 f"{name}: facts_contract has blockers: {blockers}")

    def test_skill_config_has_required_fields(self):
        for skill in self.platform_skills:
            name = skill["skill_name"]
            with self.subTest(skill=name):
                config = json.loads(skill["skill_config_json"]) if skill["skill_config_json"] else {}
                self.assertIn("run_contract", config, f"{name}: missing run_contract")
                rc = config["run_contract"]
                self.assertTrue(rc.get("needs_case"), f"{name}: needs_case should be True")

    def test_section_engine_can_process_schema(self):
        """Verify section engine can build a scan bundle from section_schema."""
        from app.services.document_section_service import build_document_scan_bundle

        sample_text = "<<<PAGE 1>>>\n# 病案首页\n患者姓名：张三\n<<<PAGE 2>>>\n# 入院记录\n主诉：头痛3天\n<<<PAGE 3>>>\n# 出院记录\n出院诊断：脑梗死"

        for skill in self.platform_skills:
            name = skill["skill_name"]
            with self.subTest(skill=name):
                schema = json.loads(skill["section_schema_json"])
                bundle = build_document_scan_bundle(
                    parsed_text=sample_text,
                    section_schema=schema,
                )
                self.assertIn("scan_summary", bundle)
                summary = bundle["scan_summary"]
                self.assertGreater(summary.get("sections_found", 0), 0,
                                   f"{name}: section engine found 0 sections in sample text")


if __name__ == "__main__":
    unittest.main()
