from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from app.core.database import close_pool, fetch_one, get_conn
from app.core.database_pg import init_pg_tables
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import AssetV1aDbFixture, builtin_dictionaries_with_virtual_ppi_alias


ROOT = Path(__file__).resolve().parents[3]
SKILL_TEMPLATE = ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1"
TEMPLATE_RULES = SKILL_TEMPLATE / "references" / "rules.json"
EXPECTED = SKILL_TEMPLATE / "eval" / "expected.json"
MATERIALIZER_PATH = ROOT / "scripts" / "materialize_asset_to_bundle.py"
spec = importlib.util.spec_from_file_location("materialize_asset_to_bundle", str(MATERIALIZER_PATH))
materializer = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules["materialize_asset_to_bundle"] = materializer
spec.loader.exec_module(materializer)


class AssetMaterializationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()
        cls.template_rules = json.loads(TEMPLATE_RULES.read_text(encoding="utf-8"))
        cls.expected = json.loads(EXPECTED.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.fixture = AssetV1aDbFixture()

    def tearDown(self) -> None:
        with get_conn() as conn:
            self.fixture.cleanup(conn)
            conn.commit()

    def _template_rule_cards(self) -> dict[str, dict]:
        return {
            str(rule["rule_id"]): dict(rule)
            for rule in self.template_rules["rules"]
        }

    def _seed_template_asset(self, conn, *, dictionaries: dict | None = None, status: str = "published", signed: bool = True) -> str:
        return self.fixture.seed_asset(
            conn,
            collection_id=f"asset-materialize-{uuid.uuid4().hex}",
            rules=self._template_rule_cards(),
            dictionaries=dictionaries or load_builtin_clinical_dictionaries(),
            collection_status=status,
            signed=signed,
            bind_to_skill=False,
        )

    def _materialize(self, collection_id: str, out_dir: Path) -> Path:
        with get_conn() as conn:
            return materializer.materialize(conn, collection_id, out_dir)

    def _run_parser(self, parser: Path, input_path: Path) -> tuple[dict, str]:
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "result.json"
            subprocess.run(
                [sys.executable, str(parser), "--input", str(input_path), "--output", str(output_path)],
                cwd=ROOT,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            text = output_path.read_text(encoding="utf-8")
            return json.loads(text), text

    def _assert_expected_case(self, parser: Path, case: dict) -> None:
        result, text = self._run_parser(parser, SKILL_TEMPLATE / "eval" / case["input"])
        expected = case["expected"]
        flags = [
            flag
            for prescription in result.get("prescriptions", [])
            for flag in prescription.get("flags", [])
        ]
        flag_codes = {flag.get("code") for flag in flags}
        statuses = {
            result.get("overall_status"),
            *(item.get("status") for item in result.get("prescriptions", [])),
            *(flag.get("status") for flag in flags),
        }

        if "overall_status" in expected:
            self.assertEqual(result.get("overall_status"), expected["overall_status"], case["case_id"])
        for field in expected.get("required_fields", []):
            self.assertIn(field, result, case["case_id"])
        for flag in expected.get("required_flags", []):
            self.assertIn(flag, flag_codes, case["case_id"])
        for flag in expected.get("forbidden_flags", []):
            self.assertNotIn(flag, flag_codes, case["case_id"])
        for status in expected.get("forbidden_statuses", []):
            self.assertNotIn(status, statuses, case["case_id"])
        for status in expected.get("required_prescription_statuses", []):
            self.assertIn(status, {item.get("status") for item in result.get("prescriptions", [])}, case["case_id"])
        for key, value in expected.get("required_input_summary", {}).items():
            self.assertEqual(result.get("input_file_summary", {}).get(key), value, f"{case['case_id']}:{key}")
        for pattern in expected.get("forbidden_text_patterns", []):
            self.assertIsNone(re.search(pattern, text), f"{case['case_id']}:{pattern}")
        for flag_code, snippets in expected.get("required_reason_substrings_by_flag", {}).items():
            joined = "\n".join(
                str(flag.get("reason") or flag.get("message") or "")
                for flag in flags
                if flag.get("code") == flag_code
            )
            self.assertTrue(joined, f"{case['case_id']}:{flag_code}")
            for snippet in snippets:
                self.assertIn(snippet, joined, f"{case['case_id']}:{flag_code}")
        for flag_code, snippets in expected.get("forbidden_reason_substrings_by_flag", {}).items():
            joined = "\n".join(
                str(flag.get("reason") or flag.get("message") or "")
                for flag in flags
                if flag.get("code") == flag_code
            )
            for snippet in snippets:
                self.assertNotIn(snippet, joined, f"{case['case_id']}:{flag_code}")

    def test_materialized_matches_v3_schema_and_hash_header(self) -> None:
        with get_conn() as conn:
            collection_id = self._seed_template_asset(conn)
            collection = fetch_one(conn, "SELECT version, content_hash FROM rule_collections WHERE collection_id = %s", (collection_id,))
            conn.commit()

        with tempfile.TemporaryDirectory() as tmp:
            rules_path = self._materialize(collection_id, Path(tmp))
            payload = json.loads(rules_path.read_text(encoding="utf-8"))

        self.assertEqual(payload["schema_version"], "ppi_prescription_rules_v3_draft")
        self.assertEqual(payload["generated_from"], f"{collection_id}@{collection['version']}+{collection['content_hash']}")
        self.assertEqual(payload["asset_collection_id"], collection_id)
        self.assertEqual(len(payload["rules"]), len(self.template_rules["rules"]))

    def test_includes_drug_class_terms_from_dicts(self) -> None:
        dictionaries = builtin_dictionaries_with_virtual_ppi_alias("测试虚拟PPI")
        with get_conn() as conn:
            collection_id = self._seed_template_asset(conn, dictionaries=dictionaries)
            conn.commit()

        with tempfile.TemporaryDirectory() as tmp:
            rules_path = self._materialize(collection_id, Path(tmp))
            payload = json.loads(rules_path.read_text(encoding="utf-8"))

        terms = payload["drug_class_terms"]
        self.assertIn("测试虚拟PPI", terms["ppi"])
        self.assertIn("伏诺拉生", terms["pcab"])
        self.assertIn("吉非替尼", terms["tki_absorption_risk_examples"])
        self.assertIn("奈非那韦", terms["antiviral_interaction_examples"])

    def test_deterministic_bytes(self) -> None:
        with get_conn() as conn:
            collection_id = self._seed_template_asset(conn)
            conn.commit()

        with tempfile.TemporaryDirectory() as tmp:
            first = self._materialize(collection_id, Path(tmp) / "a")
            second = self._materialize(collection_id, Path(tmp) / "b")
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_impl1_parser_accepts_generated_rules_in_tmpdir(self) -> None:
        with get_conn() as conn:
            collection_id = self._seed_template_asset(conn)
            conn.commit()

        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle"
            shutil.copytree(SKILL_TEMPLATE, bundle)
            self._materialize(collection_id, bundle)
            parser = bundle / "scripts" / "parse_ppi_prescriptions.py"
            for case in self.expected["cases"]:
                with self.subTest(case=case["case_id"]):
                    self._assert_expected_case(parser, case)

    def test_refuses_unpublished_and_never_writes_source_template(self) -> None:
        before_hash = hashlib.sha256(TEMPLATE_RULES.read_bytes()).hexdigest()
        before_mtime = TEMPLATE_RULES.stat().st_mtime_ns
        with get_conn() as conn:
            collection_id = self._seed_template_asset(conn, status="signed", signed=True)
            conn.commit()

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "ASSET_COLLECTION_NOT_PUBLISHED"):
                self._materialize(collection_id, Path(tmp))

        self.assertEqual(hashlib.sha256(TEMPLATE_RULES.read_bytes()).hexdigest(), before_hash)
        self.assertEqual(TEMPLATE_RULES.stat().st_mtime_ns, before_mtime)


if __name__ == "__main__":
    unittest.main()
