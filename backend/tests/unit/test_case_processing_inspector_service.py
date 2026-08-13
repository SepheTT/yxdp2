from __future__ import annotations

import json
import unittest
from unittest.mock import patch


class CaseProcessingInspectorServiceTest(unittest.TestCase):
    def test_raw_phi_guard_denies_system_owners_for_non_admin(self) -> None:
        from app.services.case_processing_inspector_service import (
            CaseProcessingInspectorError,
            _can_view_raw_phi,
            _require_raw_phi,
        )

        for owner in ("default", "system", "legacy_default"):
            run = {"owner_user_id": owner}
            self.assertFalse(_can_view_raw_phi(run, user_id=owner, role="member"))
            with self.assertRaises(CaseProcessingInspectorError):
                _require_raw_phi(run, user_id=owner, role="member")

        self.assertTrue(_can_view_raw_phi({"owner_user_id": "default"}, user_id="u1", role="admin"))
        self.assertTrue(_can_view_raw_phi({"owner_user_id": "u1"}, user_id="u1", role="member"))
        self.assertFalse(_can_view_raw_phi({"owner_user_id": "u2"}, user_id="u1", role="member"))

    def test_structured_facts_marks_non_current_source(self) -> None:
        from app.services.case_processing_inspector_service import get_case_processing_structured_facts

        run = {
            "run_id": "run-current",
            "case_id": "case-1",
            "run_status": "success",
            "owner_user_id": "u1",
        }
        row = {
            "case_id": "case-1",
            "case_version": 3,
            "patient_facts_json": '{"diagnoses":["高血压"]}',
            "clinical_facts_json": '{"medications":[{"name":"阿司匹林"}]}',
            "source_run_id": "run-other",
            "structured_status": "ready",
            "error_text": None,
            "created_at": "2026-04-29T00:00:00Z",
            "updated_at": "2026-04-29T00:00:00Z",
        }

        with patch("app.services.case_processing_inspector_service._load_run_context", return_value=run), \
             patch("app.services.case_processing_inspector_service.fetch_one", return_value=row):
            payload = get_case_processing_structured_facts(
                object(),
                "run-current",
                user_id="u1",
                role="member",
                department=None,
                is_department_head=False,
                mode="summary",
            )

        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["source_run_id"], "run-other")
        self.assertFalse(payload["is_current_run_source"])
        self.assertIn("不保证等同于当前 run", payload["warning"])
        self.assertNotIn("patient_facts", payload)

    def test_structured_facts_returns_pharmacy_core_summary(self) -> None:
        from app.services.case_processing_inspector_service import get_case_processing_structured_facts

        run = {
            "run_id": "run-current",
            "case_id": "case-1",
            "run_status": "success",
            "owner_user_id": "u1",
        }
        patient_facts = {
            "grounded_fact_set": {
                "schema_version": "grounded_fact_set/v1",
                "coverage": {
                    "eligible_units": 1,
                    "processed_units": 1,
                    "failed_units": 0,
                    "eligible_chars": 12,
                    "processed_chars": 12,
                    "complete": True,
                },
                "facts": [
                    {
                        "status": "verified",
                        "value": {"text": "不得出现在摘要中的患者原文"},
                        "source_refs": [{"quote_text": "不得出现在摘要中的患者原文"}],
                    }
                ],
            },
            "pharmacy_core": {
                "schema_version": "pharmacy_l1_core_v0",
                "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": None},
                "encounter_context": {"admission_time": "", "discharge_time": "2026-01-10", "encounter_phase": "discharge"},
                "medication_orders": [
                    {"raw_name": "奥美拉唑", "phase": "discharge", "source_refs": [{"chunk_id": "c1"}]},
                    {"raw_name": "阿司匹林", "phase": "unknown", "source_refs": []},
                ],
                "key_labs": [
                    {"name": "肌酐", "source_refs": []},
                ],
                "missingness": [
                    {"key": "missing_weight", "status": "unknown", "related_path": "patient_facts.pharmacy_core.patient_basics.weight_kg", "detail": "", "source_refs": []},
                ],
            }
        }
        row = {
            "case_id": "case-1",
            "case_version": 1,
            "patient_facts_json": json.dumps(patient_facts, ensure_ascii=False),
            "clinical_facts_json": "{}",
            "source_run_id": "run-current",
            "structured_status": "ready",
            "error_text": None,
            "created_at": "2026-04-29T00:00:00Z",
            "updated_at": "2026-04-29T00:00:00Z",
        }

        with patch("app.services.case_processing_inspector_service._load_run_context", return_value=run), \
             patch("app.services.case_processing_inspector_service.fetch_one", return_value=row):
            payload = get_case_processing_structured_facts(
                object(),
                "run-current",
                user_id="u1",
                role="member",
                department=None,
                is_department_head=False,
                mode="summary",
            )

        summary = payload["pharmacy_core_summary"]
        self.assertEqual(summary["status"], "ready")
        self.assertEqual(summary["schema_version"], "pharmacy_l1_core_v0")
        self.assertEqual(summary["medication_order_count"], 2)
        self.assertEqual(summary["key_lab_count"], 1)
        self.assertEqual(summary["orders_without_source_refs"], 1)
        self.assertEqual(summary["key_labs_without_source_refs"], 1)
        self.assertEqual(summary["missingness_keys"], ["missing_weight"])
        self.assertEqual(summary["phase_counts"], {"discharge": 1, "unknown": 1})
        self.assertEqual(payload["grounded_fact_summary"]["fact_count"], 1)
        self.assertEqual(payload["grounded_fact_summary"]["status_counts"], {"verified": 1})
        self.assertNotIn("patient_facts", payload)
        self.assertNotIn("grounded_fact_set", payload)
        self.assertNotIn("不得出现在摘要中的患者原文", json.dumps(payload, ensure_ascii=False))

    def test_structured_facts_full_records_access_for_owner(self) -> None:
        from app.services.case_processing_inspector_service import get_case_processing_structured_facts

        run = {
            "run_id": "run-current",
            "case_id": "case-1",
            "run_status": "success",
            "owner_user_id": "u1",
        }
        row = {
            "case_id": "case-1",
            "case_version": 1,
            "patient_facts_json": '{"allergies":[]}',
            "clinical_facts_json": '{"labs":[]}',
            "source_run_id": "run-current",
            "structured_status": "ready",
            "error_text": None,
            "created_at": "2026-04-29T00:00:00Z",
            "updated_at": "2026-04-29T00:00:00Z",
        }

        with patch("app.services.case_processing_inspector_service._load_run_context", return_value=run), \
             patch("app.services.case_processing_inspector_service.fetch_one", return_value=row), \
             patch("app.services.case_processing_inspector_service._primary_case_file_id", return_value="file-1"), \
             patch("app.services.case_processing_inspector_service._record_access") as record_access:
            payload = get_case_processing_structured_facts(
                object(),
                "run-current",
                user_id="u1",
                role="member",
                department=None,
                is_department_head=False,
                mode="full",
            )

        self.assertIn("patient_facts", payload)
        record_access.assert_called_once()
        self.assertEqual(record_access.call_args.kwargs["access_type"], "structured_facts_full")
        self.assertEqual(record_access.call_args.kwargs["source_id"], "file-1")
        self.assertEqual(record_access.call_args.kwargs["source_chunk_id"], "case-1")

    def test_partial_status_is_not_reported_as_pending(self) -> None:
        from app.services.case_processing_inspector_service import _normalize_status

        self.assertEqual(_normalize_status("partial"), "ready_partial")
        self.assertEqual(_normalize_status("partial_failed"), "ready_partial")

    def test_pages_search_miss_records_access_without_rows_crash(self) -> None:
        from app.services.case_processing_inspector_service import get_case_processing_pages

        run = {
            "run_id": "run-current",
            "case_id": "case-1",
            "run_status": "success",
            "owner_user_id": "u1",
        }
        files = [
            {
                "file_id": "file-1",
                "source_file_id": "sf-1",
                "original_name": "case.pdf",
                "parsed_page_count": 2,
            }
        ]

        with patch("app.services.case_processing_inspector_service._load_run_context", return_value=run), \
             patch("app.services.case_processing_inspector_service._list_case_files", return_value=files), \
             patch("app.services.case_processing_inspector_service._count_table", return_value=0), \
             patch("app.services.case_processing_inspector_service.fetch_all", return_value=[]), \
             patch("app.services.case_processing_inspector_service._record_access") as record_access:
            payload = get_case_processing_pages(
                object(),
                "run-current",
                user_id="u1",
                role="member",
                department=None,
                is_department_head=False,
                q="no-hit",
            )

        self.assertEqual(payload["status"], "ready_empty")
        self.assertEqual(payload["items"], [])
        record_access.assert_called_once()
        self.assertEqual(record_access.call_args.kwargs["source_id"], "file-1")
        self.assertIsNone(record_access.call_args.kwargs["requested_page_no"])

    def test_count_case_chunks_counts_only_current_run(self) -> None:
        from app.services.case_processing_inspector_service import _count_case_chunks

        captured: dict[str, object] = {}

        def fake_fetch_one(_conn: object, query: str, params: tuple[object, ...]) -> dict[str, int]:
            captured["query"] = query
            captured["params"] = params
            return {"count": 7}

        with patch("app.services.case_processing_inspector_service.get_retrieval_chunks_table", return_value="retrieval_chunks"), \
             patch("app.services.case_processing_inspector_service.fetch_one", side_effect=fake_fetch_one):
            count = _count_case_chunks(object(), run_id="run-1", case_id="case-1", case_version=3)

        self.assertEqual(count, 7)
        self.assertEqual(captured["params"], ("run-1",))
        self.assertIn("run_id = %s", str(captured["query"]))
        self.assertNotIn("case_id = %s", str(captured["query"]))

    def test_section_schema_hash_falls_back_to_skill_snapshot(self) -> None:
        from app.services.case_processing_inspector_service import _section_schema_hash_for_run
        from app.services.document_section_service import compute_section_schema_hash

        section_schema = {"sections": [{"section_type": "admission_note", "title": "入院记录"}]}
        facts_contract = {"required_facts": ["diagnosis"]}
        run = {
            "qc_skill_id": "skill-1",
            "selected_skills_json": json.dumps(
                [
                    {
                        "skill_id": "skill-1",
                        "skill_version_id": "sv-deleted",
                        "version_label": "v1",
                        "capability_type": "chart_qc",
                    }
                ],
                ensure_ascii=False,
            ),
            "skill_snapshot_json": json.dumps(
                {
                    "skill_id": "skill-1",
                    "skill_name": "病历质控",
                    "skill_code": "chart-qc",
                    "skill_version_id": "sv-deleted",
                    "version_label": "v1",
                    "capability_type": "chart_qc",
                    "section_schema_json": json.dumps(section_schema, ensure_ascii=False),
                    "facts_contract": facts_contract,
                },
                ensure_ascii=False,
            ),
        }

        with patch("app.services.case_processing_inspector_service.fetch_one", return_value=None):
            schema_hash, row = _section_schema_hash_for_run(object(), run)

        self.assertEqual(schema_hash, compute_section_schema_hash(section_schema, facts_contract))
        self.assertIsNotNone(row)
        self.assertTrue(row["snapshot_fallback"])
        self.assertEqual(row["skill_id"], "skill-1")
        self.assertEqual(row["skill_name"], "病历质控")


if __name__ == "__main__":
    unittest.main()
