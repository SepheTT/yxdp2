from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.publish_gate import validate_nl_authored_publish


class TestSkillNormalizerPublishGate(unittest.TestCase):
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

    def _insert_case_and_dryrun(self, conn, *, run_id: str) -> None:
        case_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at, run_purpose)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (run_id, case_id, '["chart_qc_case_review"]', "success", now, "authoring_dryrun"),
        )

    def _insert_doc(self, conn, *, kb_tier: str = "system", visibility_scope: str = "system") -> str:
        doc_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, upload_status, parse_status, index_status,
              created_at, is_searchable, kb_tier, visibility_scope
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)
            """,
            (doc_id, "doc", "guideline", "done", "success", "done", now, kb_tier, visibility_scope),
        )
        return doc_id

    def _insert_skill_and_version(
        self,
        conn,
        *,
        authoring_source: str = "nl_clinical_method_authoring_v1",
        source_type: str = "guideline_doc",
        applicable_review_type: str = "chart_qc_case_review",
        method_source_doc_id: str | None = None,
        source_doc_ids_json: str | None = None,
        method_version: str = "1.0.0",
        method_compile_hash: str = "abc123",
        last_dryrun_run_id: str = "run-1",
        dryrun_approved: bool = True,
    ) -> tuple[str, str]:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (skill_id, "nl skill", f"nl_{uuid.uuid4().hex[:8]}", "record", applicable_review_type, "draft", now, now),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, authoring_source, source_type,
              method_source_doc_id, source_doc_ids_json, method_version, method_compile_hash,
              last_dryrun_run_id, dryrun_approved_at, runtime_adapter, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "draft-v1",
                authoring_source,
                source_type,
                method_source_doc_id,
                source_doc_ids_json,
                method_version,
                method_compile_hash,
                last_dryrun_run_id,
                now if dryrun_approved else None,
                "clinical_case",
                now,
            ),
        )
        return skill_id, version_id

    def test_guideline_doc_validates_successfully(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            validate_nl_authored_publish(
                conn,
                skill_id,
                version_id,
                user_id="admin",
                is_admin=True,
            )
            conn.rollback()

    def test_clinical_experience_direct_publish_is_forbidden(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                source_type="clinical_experience",
                method_source_doc_id=None,
                source_doc_ids_json=None,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("clinical_experience_production_forbidden", str(ctx.exception))
            conn.rollback()

    def test_source_doc_access_changed_raises_invariant_violation(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn, kb_tier="personal", visibility_scope="user")
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("audit_invariant_violation: source_doc_access_changed", str(ctx.exception))
            conn.rollback()

    def test_non_whitelisted_review_type_is_rejected(self) -> None:
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            self._insert_case_and_dryrun(conn, run_id=run_id)
            doc_id = self._insert_doc(conn)
            skill_id, version_id = self._insert_skill_and_version(
                conn,
                applicable_review_type="general_task",
                method_source_doc_id=doc_id,
                source_doc_ids_json='["%s"]' % doc_id,
                last_dryrun_run_id=run_id,
            )

            with self.assertRaises(ValueError) as ctx:
                validate_nl_authored_publish(
                    conn,
                    skill_id,
                    version_id,
                    user_id="admin",
                    is_admin=True,
                )
            self.assertIn("applicable_review_type_not_allowed", str(ctx.exception))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
