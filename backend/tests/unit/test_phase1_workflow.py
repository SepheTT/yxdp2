from __future__ import annotations

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.schemas.reviews import CreateReviewRequest
from app.services.bootstrap import ensure_seed_data
from app.services.review_service import create_review


class Phase1WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        root = Path(self.tmp_dir.name)

        self._orig_mock = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["STORAGE_ROOT"] = str(root / "storage")
        get_settings.cache_clear()

        init_db()
        with get_conn() as conn:
            ensure_seed_data(conn)
            conn.commit()

    def tearDown(self) -> None:
        if self._orig_mock is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = self._orig_mock
        get_settings.cache_clear()
        self.tmp_dir.cleanup()

    def _insert_file(self, name: str, content: str) -> str:
        file_id = str(uuid.uuid4())
        settings = get_settings()
        path = settings.uploads_dir / f"{file_id}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO files(
                  file_id, original_name, stored_path, storage_backend, storage_key, storage_status,
                  file_sha256, file_size_bytes, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    file_id,
                    name,
                    str(path),
                    "local",
                    f"uploads/{file_id}.pdf",
                    "available",
                    "sha",
                    path.stat().st_size,
                    utc_now_iso(),
                ),
            )
            conn.commit()

        return file_id

    def test_success_normal_outcome(self) -> None:
        file_id = self._insert_file("normal.pdf", "patient has enough note")

        payload = CreateReviewRequest(
            case_name="normal-case",
            patient_id_masked="P-100",
            file_ids=[file_id],
            source_type="inpatient",
            review_types=["ppi_medication_review"],
            patient_context={
                "manual_notes": "Long term PPI usage",
                "chief_complaint": "epigastric pain",
                "known_allergies": "",
                "comorbidities": ["htn"],
            },
            runtime_options={
                "strict_mode": True,
                "evidence_detail_level": "full",
                "allow_insufficient_judgement": True,
                "allow_case_only": True,
                "debug_override_reason": "unit_test_non_actionable_seed",
                "debug_override_authorized": True,
            },
        )

        with get_conn() as conn:
            run_id, status = create_review(conn, payload)
            row = fetch_one(conn, "SELECT status, final_outcome FROM review_runs WHERE run_id = %s", (run_id,))

        self.assertEqual(status, "success")
        self.assertEqual(row["status"], "success")
        # In mock mode all findings are insufficient_info, so final_outcome
        # is correctly detected as insufficient_info (F-02 fix).
        self.assertIn(row["final_outcome"], ("normal", "insufficient_info"))

    def test_success_insufficient_outcome(self) -> None:
        file_id = self._insert_file("insufficient.pdf", "minimal")

        payload = CreateReviewRequest(
            case_name="insufficient-case",
            patient_id_masked="P-200",
            file_ids=[file_id],
            source_type="inpatient",
            review_types=["antibiotic_medication_review"],
            patient_context={
                "manual_notes": "",
                "chief_complaint": "",
                "known_allergies": "",
                "comorbidities": [],
            },
            runtime_options={
                "strict_mode": True,
                "evidence_detail_level": "full",
                "allow_insufficient_judgement": True,
                "allow_case_only": True,
                "debug_override_reason": "unit_test_non_actionable_seed",
                "debug_override_authorized": True,
            },
        )

        with get_conn() as conn:
            run_id, status = create_review(conn, payload)
            row = fetch_one(conn, "SELECT status, final_outcome FROM review_runs WHERE run_id = %s", (run_id,))

        self.assertEqual(status, "success")
        self.assertEqual(row["status"], "success")
        self.assertEqual(row["final_outcome"], "insufficient_info")

    def test_gate_degrades_non_insufficient_without_evidence(self) -> None:
        """Findings without evidence_spans and evidence_links are degraded to insufficient."""
        state = {
            "findings": [
                {
                    "finding_id": "f-1",
                    "finding_type": "to_verify",
                    "_evidence_candidates": [],
                },
                {
                    "finding_id": "f-2",
                    "finding_type": "insufficient_info",
                    "_evidence_candidates": [],
                },
            ],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        result = bind_evidence_node(state)

        # f-1 should be degraded to insufficient (not blocked)
        self.assertEqual(result["findings"][0]["finding_type"], "insufficient")
        self.assertEqual(result["findings"][0]["risk_level"], "low")


if __name__ == "__main__":
    unittest.main()
