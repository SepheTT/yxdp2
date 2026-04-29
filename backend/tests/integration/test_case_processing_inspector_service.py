from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, get_conn, init_db, utc_now_iso
from app.services.case_processing_inspector_service import (
    get_case_processing_evidence,
    get_case_processing_pages,
    get_case_processing_structured_facts,
    get_case_processing_summary,
)
from app.services.document_section_service import compute_section_schema_hash


class TestCaseProcessingInspectorIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def _insert_skill(self, conn) -> tuple[str, str, str]:
        now = utc_now_iso()
        suffix = uuid.uuid4().hex[:10]
        skill_id = f"skill-{suffix}"
        version_id = f"version-{suffix}"
        section_schema = {
            "schema_id": "test_schema",
            "sections": [
                {"section_type": "admission", "keywords": ["入院记录"], "is_required": True},
            ],
        }
        facts_contract = {"contract_id": "test_contract"}
        schema_hash = compute_section_schema_hash(section_schema, facts_contract)
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, owner_user_id, updated_by,
              created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "inspector integration skill",
                f"inspector_{suffix}",
                "record",
                "chart_qc_case_review",
                "case",
                "chart_qc",
                "published",
                "owner-1",
                "owner-1",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, is_published,
              section_schema_json, facts_contract_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1",
                1,
                '{"schema_id":"test_schema","sections":[{"section_type":"admission","keywords":["入院记录"],"is_required":true}]}',
                '{"contract_id":"test_contract"}',
                now,
            ),
        )
        return skill_id, version_id, schema_hash

    def _insert_case_run(
        self,
        conn,
        *,
        run_status: str,
        qc_status: str = "succeeded",
        with_page: bool = False,
        with_sections: bool = False,
        with_facts: bool = False,
        with_finding: bool = False,
    ) -> dict[str, str]:
        now = utc_now_iso()
        suffix = uuid.uuid4().hex
        owner = f"owner-{suffix[:8]}"
        case_id = f"case-{suffix}"
        run_id = f"run-{suffix}"
        file_id = f"file-{suffix}"
        source_file_id = f"sf-{suffix}"
        skill_id, version_id, schema_hash = self._insert_skill(conn)

        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, case_version, created_at) VALUES (%s, %s, %s, %s, %s)",
            (case_id, "inspector case", "P-001", 1, now),
        )
        execute(
            conn,
            """
            INSERT INTO files(
              file_id, original_name, storage_key, file_sha256, file_size_bytes,
              uploaded_by, owner_user_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (file_id, "case.pdf", f"tests/{file_id}.pdf", uuid.uuid4().hex, 128, owner, owner, now),
        )
        execute(
            conn,
            "INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at) VALUES (%s, %s, %s, %s, %s)",
            (f"rcf-{suffix}", case_id, file_id, 1, now),
        )
        execute(
            conn,
            "INSERT INTO source_file(source_file_id, storage_file_id, display_name, mime_type, page_count) VALUES (%s, %s, %s, %s, %s)",
            (source_file_id, file_id, "case.pdf", "application/pdf", 1),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(
              run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
              runner_scope, primary_skill_id, status, final_outcome, owner_user_id,
              visibility_scope, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                case_id,
                '["chart_qc_case_review"]',
                f'["{skill_id}"]',
                f'[{{"skill_id":"{skill_id}","skill_version_id":"{version_id}","version_label":"v1","review_type":"chart_qc_case_review"}}]',
                "case",
                skill_id,
                run_status,
                "normal",
                owner,
                "user",
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO qc_run(qc_run_id, review_run_id, source_file_id, run_type, skill_id, capability_type, status, sequence_no, attempt_no, is_active, execution_path, dirty_tree)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_id, run_id, source_file_id, "full", skill_id, "chart_qc", qc_status, 0, 1, True, "v2_declarative", False),
        )
        if with_page:
            execute(
                conn,
                "INSERT INTO pdf_page(pdf_page_id, source_file_id, page_number, raw_text, ocr_text, text_source) VALUES (%s, %s, %s, %s, %s, %s)",
                (f"page-{suffix}", source_file_id, 1, "raw 入院记录", "ocr 入院记录", "raw_text"),
            )
        if with_sections:
            execute(
                conn,
                """
                INSERT INTO case_document_sections(
                  case_id, section_schema_hash, case_version, sections_json,
                  scan_summary_json, source_run_id, section_status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    case_id,
                    schema_hash,
                    1,
                    '{"sections":[{"section_type":"admission","instance_name":"入院记录","pages":[1],"text":"section text","char_count":12}]}',
                    '{"sections_found":1}',
                    run_id,
                    "ready",
                    now,
                    now,
                ),
            )
        if with_facts:
            execute(
                conn,
                """
                INSERT INTO case_structured_facts(
                  case_id, case_version, patient_facts_json, clinical_facts_json,
                  source_run_id, structured_status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (case_id, 1, '{"name":"masked"}', '{"diagnoses":["test"]}', run_id, "ready", now, now),
            )
        if with_finding:
            finding_id = f"finding-{suffix}"
            execute(
                conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, finding_type, blocked, case_skill_run_id,
                  capability_type, evidence_status, title, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (finding_id, run_id, "issue", 0, run_id, "chart_qc", "anchored", "test finding", now),
            )
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, doc_title, page_no, quote_text,
                  source_scope, source_kind, source_id, anchor_owner_kind,
                  anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (f"ev-{suffix}", finding_id, "case.pdf", 1, "quote", "case", "case", file_id, "finding", finding_id, now),
            )
        return {"run_id": run_id, "owner": owner}

    def test_finalized_run_returns_core_tabs(self) -> None:
        with get_conn() as conn:
            fixture = self._insert_case_run(
                conn,
                run_status="success",
                with_page=True,
                with_sections=True,
                with_facts=True,
                with_finding=True,
            )
            summary = get_case_processing_summary(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )
            pages = get_case_processing_pages(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )
            facts = get_case_processing_structured_facts(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )
            evidence = get_case_processing_evidence(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )

            self.assertEqual(summary["tabs"]["pages"]["status"], "ready")
            self.assertEqual(summary["tabs"]["document_sections"]["count"], 1)
            self.assertEqual(pages["total"], 1)
            self.assertEqual(facts["status"], "ready")
            self.assertEqual(evidence["total"], 1)
            conn.rollback()

    def test_running_run_returns_partial_states(self) -> None:
        with get_conn() as conn:
            fixture = self._insert_case_run(conn, run_status="running", qc_status="running")
            summary = get_case_processing_summary(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )

            self.assertEqual(summary["tabs"]["pages"]["status"], "pending")
            self.assertEqual(summary["tabs"]["structured_facts"]["status"], "pending")
            self.assertEqual(summary["tabs"]["document_sections"]["status"], "pending")
            self.assertFalse(summary["refresh"]["is_terminal"])
            conn.rollback()

    def test_finalized_run_without_page_cache_is_ready_empty(self) -> None:
        with get_conn() as conn:
            fixture = self._insert_case_run(conn, run_status="success")
            summary = get_case_processing_summary(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )
            pages = get_case_processing_pages(
                conn,
                fixture["run_id"],
                user_id=fixture["owner"],
                role="member",
                department=None,
                is_department_head=False,
            )

            self.assertEqual(summary["tabs"]["pages"]["status"], "ready_empty")
            self.assertEqual(pages["status"], "ready_empty")
            self.assertEqual(pages["items"], [])
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
