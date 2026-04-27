from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.fixtures_registry import Fixture


class TestSkillNormalizerDryrun(unittest.TestCase):
    @patch("app.services.skill_normalizer.dryrun_service._enqueue_review_workflow_job")
    @patch("app.services.skill_normalizer.dryrun_service.register_copied_file")
    @patch("app.services.skill_normalizer.dryrun_service.load_fixture")
    @patch("app.services.skill_normalizer.dryrun_service._ensure_review_case")
    @patch("app.services.skill_normalizer.dryrun_service._resolve_review_approval_and_dept")
    @patch("app.services.skill_normalizer.dryrun_service.resolve_readable_doc_ids")
    @patch("app.services.skill_normalizer.dryrun_service.get_kb_default_pdf_parse_strategy")
    @patch("app.services.skill_normalizer.dryrun_service._materialize_reference_bindings")
    @patch("app.services.skill_normalizer.dryrun_service._assert_draft_access")
    @patch("app.services.skill_normalizer.dryrun_service._load_draft_for_dryrun")
    @patch("app.services.skill_normalizer.dryrun_service.fetch_one")
    @patch("app.services.skill_normalizer.dryrun_service.execute")
    def test_run_dryrun_inserts_authoring_run_purpose_and_enqueues(
        self,
        mock_execute,
        mock_fetch_one,
        mock_load_draft,
        mock_assert_access,
        mock_materialize_bindings,
        mock_parse_strategy,
        mock_resolve_docs,
        mock_resolve_approval,
        mock_ensure_case,
        mock_load_fixture,
        mock_register_file,
        mock_enqueue,
    ) -> None:
        """run_dryrun must persist a queued review_run with run_purpose=authoring_dryrun
        and enqueue a worker job. It must NOT execute the engine inline — that's the
        worker's job, gated by the V2 takeover settings override (PR-C runtime)."""
        from app.services.skill_normalizer.dryrun_service import run_dryrun

        mock_load_draft.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "is_published": 0,
            "source_doc_ids_json": '["doc-1"]',
            "owner_user_id": "member-1",
            "updated_by": "member-1",
        }
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "applicable_review_type": "chart_qc_case_review",
            "execution_profile": "medical_strict",
            "department_id": None,
        }
        mock_load_fixture.return_value = Fixture.model_validate(
            {
                "fixture_id": "fixture-1",
                "title": "Canonical",
                "scenario_kind": "canonical_case",
                "category": "chart_qc",
                "status": "ready",
                "compliance_notice": "synthetic",
                "patient_record_text": "主诉：咳嗽发热。",
                "expected_sections": [],
                "expected_facts": [],
                "expert_baseline_findings": [],
            }
        )
        mock_parse_strategy.return_value = "text_layer_only"
        mock_resolve_docs.return_value = ["doc-1"]
        mock_resolve_approval.return_value = ("none", None)
        mock_ensure_case.return_value = ("case-1", 1)
        mock_register_file.return_value = {"file_id": "file-1"}
        # _enqueue_review_workflow_job is async; the production code wraps it in
        # asyncio.run() so we simply provide an awaitable-compatible coroutine here.
        async def _noop_enqueue(*_a, **_kw):
            return None

        mock_enqueue.side_effect = _noop_enqueue
        conn = MagicMock()

        result = run_dryrun(
            conn,
            draft_version_id="draft-1",
            fixture_id="fixture-1",
            current_user_id="member-1",
            is_admin=False,
        )

        self.assertEqual(result.run_purpose, "authoring_dryrun")
        # Status returned to the API caller is 'queued' — the worker will move it
        # through running → success/failed/blocked asynchronously.
        self.assertEqual(result.status, "queued")
        self.assertEqual(result.findings_count, 0)
        # The INSERT must include run_purpose=authoring_dryrun.
        insert_sql = mock_execute.call_args.args[1]
        insert_params = mock_execute.call_args.args[2]
        self.assertIn("run_purpose", insert_sql)
        self.assertIn("authoring_dryrun", insert_params)
        mock_materialize_bindings.assert_called_once_with(conn, skill_id="skill-1", doc_ids=["doc-1"])
        mock_assert_access.assert_called_once()
        # enqueue must have been called exactly once (no V1 sync execution).
        self.assertEqual(mock_enqueue.call_count, 1)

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

    def test_approve_dryrun_marks_version(self) -> None:
        from app.services.skill_normalizer.dryrun_service import approve_dryrun

        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            draft_id = str(uuid.uuid4())
            run_id = str(uuid.uuid4())
            case_id = str(uuid.uuid4())
            now = utc_now_iso()

            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "dryrun skill",
                    f"dryrun_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "draft",
                    "member-1",
                    "member-1",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, source_type, authoring_source, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    draft_id,
                    skill_id,
                    "v0.1",
                    "guideline_doc",
                    "nl_clinical_method_authoring_v1",
                    0,
                    now,
                ),
            )
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_id, "fixture", "P001", now),
            )
            execute(
                conn,
                """
                INSERT INTO review_runs(
                  run_id, case_id, review_types_json, skill_ids_json, runner_scope, primary_skill_id,
                  status, final_outcome, created_at, run_purpose
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    case_id,
                    '["chart_qc_case_review"]',
                    dumps_json([skill_id]),
                    "case",
                    skill_id,
                    "success",
                    "normal",
                    now,
                    "authoring_dryrun",
                ),
            )

            result = approve_dryrun(
                conn,
                draft_version_id=draft_id,
                run_id=run_id,
                current_user_id="member-1",
                is_admin=False,
            )

            self.assertEqual(result.run_id, run_id)
            row = fetch_one(
                conn,
                """
                SELECT last_dryrun_run_id, dryrun_approved_at
                FROM skill_versions
                WHERE skill_version_id = %s
                """,
                (draft_id,),
            )
            self.assertEqual(row["last_dryrun_run_id"], run_id)
            self.assertTrue(row["dryrun_approved_at"])
            conn.rollback()
