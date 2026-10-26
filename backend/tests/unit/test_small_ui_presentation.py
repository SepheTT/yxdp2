"""Display-only projections preserve identity and evidence result codes."""
from tests.support import test_env  # noqa: F401
import copy
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from app.api.v1.patient_records import _version_view
from app.services import patient_record_result_contract as gate
from tests.unit import test_patient_record_result_contract as fixtures


class SmallUIPresentationTests(unittest.TestCase):
    def test_his_source_number_is_only_a_read_projection_and_pdf_unchanged(self):
        row = dict(version_id="v", encounter_id=None, document_id="d", uploaded_by="owner", upload_sequence=1,
            original_name="hospital-record.json", file_sha256="0" * 64, created_at="now", status="active", revision=1,
            source_kind="mda_medcase", source_metadata_json={"source": {"mc_code": "00012345", "source_read_completed_at": "now"}, "processing_mode": "full"})
        original = copy.deepcopy(row)
        view = _version_view(row)
        self.assertEqual(view["source_record_number"], "00012345")
        self.assertIsNone(view["encounter_id"])
        self.assertEqual(view["original_name"], "hospital-record.json")
        self.assertEqual(row, original)
        row["source_metadata_json"]["source"].pop("mc_code")
        self.assertIsNone(_version_view(row)["source_record_number"])
        row.update(source_kind="pdf", original_name="original.pdf")
        pdf = _version_view(row)
        self.assertEqual(pdf["original_name"], "original.pdf")
        self.assertNotIn("source_record_number", pdf)

    def validate(self, report, fixture):
        context, source, registry, _ = fixture
        with patch.object(gate.contexts, "start_run_context", return_value=(context, {}, {})), \
             patch.object(gate.contexts, "receipt_context", return_value=(context, {}, {})), \
             patch.object(gate.evidence, "lookup", return_value=source):
            return gate.validate_report(None, "run", json.dumps(report), registry)

    def test_rendered_report_status_labels_and_structured_contract_stay_separate(self):
        fixture = fixtures.fixture(); report = fixture[3]
        result = self.validate(report, fixture)
        self.assertEqual(result["output_object"]["record_evidence_status"], "verified")
        self.assertEqual(result["output_object"]["basis_status"], "source_verified")
        self.assertIn("病历引用状态：已核实", result["output"])
        self.assertIn("依据状态：来源已核实", result["output"])
        self.assertNotIn("病历引用状态：verified", result["output"])
        before = copy.deepcopy(result["output_object"])
        gate.render_report(result["output_object"])
        self.assertEqual(before, result["output_object"])

    def test_not_found_is_chinese_without_inventing_evidence(self):
        fixture = fixtures.fixture(); report = fixture[3]; report.update(facts=[], issues=[])
        result = self.validate(report, fixture)
        self.assertIn("病历引用状态：未找到", result["output"])
        self.assertEqual(result["output_object"]["record_evidence_status"], "not_found")
        self.assertEqual(result["output_object"]["facts"], [])


class SmallUIFrontendTests(unittest.TestCase):
    def test_actual_resource_list_and_result_components(self):
        frontend = Path(__file__).resolve().parents[3] / "frontend"
        deps = Path(os.environ.get("FRONTEND_TEST_NODE_MODULES") or frontend / "node_modules")
        env = dict(os.environ, NODE_PATH=str(deps))
        for name in ("skill-editor/SkillResourcePanel.bundle.dom.test.tsx",
                     "patient-records/PatientRecordsPage.dom.test.tsx",
                     "skill-run/RunWarningContent.dom.test.tsx",
                     "skill-run/SkillRunDetailPage.summary.dom.test.tsx",
                     "result-view/AuthorResult.dom.test.tsx"):
            result = subprocess.run([str(deps / ".bin/tsx"), "src/components/" + name],
                cwd=frontend, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
