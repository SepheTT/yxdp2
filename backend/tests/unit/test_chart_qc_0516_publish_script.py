from __future__ import annotations

import json
import unittest

from scripts import publish_chart_qc_0516_skill as publish_script


class ChartQc0516PublishScriptTests(unittest.TestCase):
    def test_version_payload_is_package_backed_clinical_case(self) -> None:
        manifest, issues = publish_script._validate_package()
        payload = publish_script._version_payload(manifest)

        self.assertEqual(issues, [])
        self.assertEqual(payload["package_id"], "canonical-chart-qc-0516-package")
        self.assertEqual(payload["runtime_adapter"], "clinical_case")
        self.assertEqual(payload["runtime_mode"], "default")
        self.assertEqual(payload["method_compile_hash"], manifest["package_hash"])
        self.assertEqual(payload["reasoning_schema"]["max_parallel"], 2)
        self.assertEqual(payload["reasoning_schema"]["formal_qc_deterministic_subset"]["checkpoint_count"], 67)
        self.assertEqual(payload["launch_contract"]["accepts_file_types"], ["pdf"])
        self.assertIs(payload["launch_contract"]["needs_case_pdf"], True)

    def test_publish_report_records_materialized_ids_without_phi(self) -> None:
        report = json.loads(publish_script.REPORT_PATH.read_text(encoding="utf-8"))

        self.assertEqual(report["verdict"], {"status": "pass", "blocking": []})
        self.assertEqual(report["skill"]["skill_name"], "病历质控0516")
        self.assertEqual(report["version"]["package_id"], "canonical-chart-qc-0516-package")
        self.assertEqual(report["external_readiness"]["status"], "ready")
        self.assertEqual(report["kb_bindings"]["source_reference_binding_count"], 2)
        self.assertEqual(report["kb_bindings"]["target_reference_binding_count"], 2)
        self.assertEqual(report["kb_bindings"]["readable_reference_doc_count"], 2)
        self.assertEqual(len(report["verification"]["reference_kb_bindings"]), 2)
        serialized = json.dumps(report, ensure_ascii=False)
        for forbidden in ("370283197605221824", "49557184", "10073139001", "Downloads/病历"):
            self.assertNotIn(forbidden, serialized)


if __name__ == "__main__":
    unittest.main()
