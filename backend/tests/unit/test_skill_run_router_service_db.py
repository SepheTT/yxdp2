from __future__ import annotations

import asyncio
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, get_conn, init_db, utc_now_iso
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.skill_run_router_service import _resolve_runner_scope, create_skill_run


class TestSkillRunRouterServiceDb(unittest.TestCase):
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

    def _insert_skill(
        self,
        *,
        execution_profile: str = "medical_strict",
        domain_engine: str = "clinical",
        capability_type: str = "stroke_medication_review",
        status: str = "published",
    ) -> str:
        skill_id = str(uuid.uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skills(
                    skill_id, skill_name, skill_code, skill_category,
                    applicable_review_type, status, execution_profile,
                    domain_engine, capability_type, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    f"skill-{skill_id[:8]}",
                    f"skill_{uuid.uuid4().hex[:8]}",
                    "drug",
                    capability_type,
                    status,
                    execution_profile,
                    domain_engine,
                    capability_type,
                    now,
                    now,
                ),
            )
            conn.commit()
        return skill_id

    def _insert_skill_version(
        self,
        skill_id: str,
        *,
        runtime_adapter: str,
        runtime_mode: str = "default",
        is_published: int = 1,
    ) -> str:
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                    skill_version_id, skill_id, version_label,
                    runtime_adapter, runtime_mode, is_published, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (version_id, skill_id, "v1", runtime_adapter, runtime_mode, is_published, now),
            )
            conn.commit()
        return version_id

    def _cleanup_skill(self, skill_id: str) -> None:
        with get_conn() as conn:
            execute(conn, "DELETE FROM skill_versions WHERE skill_id = %s", (skill_id,))
            execute(conn, "DELETE FROM skills WHERE skill_id = %s", (skill_id,))
            conn.commit()

    @patch("app.services.skill_run_router_service.get_settings")
    def test_resolve_runner_scope_reads_launch_contract_when_v2_flag_enabled(
        self,
        mock_get_settings,
    ) -> None:
        mock_get_settings.return_value.feature_launch_contract_v2_infer = True

        scope = _resolve_runner_scope(
            {
                "runtime_adapter": "clinical_case",
                "domain_engine": "clinical",
                "_launch_contract": {"runner_scope": "general"},
            }
        )

        self.assertEqual(scope, "general")

    @patch("app.services.skill_run_router_service.get_settings")
    def test_resolve_runner_scope_falls_back_when_v2_flag_disabled(
        self,
        mock_get_settings,
    ) -> None:
        mock_get_settings.return_value.feature_launch_contract_v2_infer = False

        scope = _resolve_runner_scope(
            {
                "runtime_adapter": "clinical_case",
                "domain_engine": "clinical",
                "_launch_contract": {"runner_scope": "general"},
            }
        )

        self.assertEqual(scope, "case")

    @patch("app.services.skill_run_router_service.get_settings")
    def test_resolve_runner_scope_routes_prescription_json_to_case(self, mock_get_settings) -> None:
        mock_get_settings.return_value.feature_launch_contract_v2_infer = False

        scope = _resolve_runner_scope(
            {
                "runtime_adapter": "clinical_prescription_json",
                "domain_engine": "clinical",
            }
        )

        self.assertEqual(scope, "case")

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    def test_create_skill_run_case_routes_without_skills_runtime_adapter_column(
        self,
        mock_create_review_queued,
    ) -> None:
        skill_id = self._insert_skill()
        mock_create_review_queued.return_value = ("run-case-db", "queued")
        payload = SkillRunCreateRequest(skill_id=skill_id, input_files=["file-1"])

        try:
            with get_conn() as conn:
                result = asyncio.run(
                    create_skill_run(
                        conn,
                        payload,
                        user_id="member-1",
                        is_admin=False,
                        role="member",
                    )
                )
        finally:
            self._cleanup_skill(skill_id)

        self.assertEqual(result["runner_scope"], "case")
        self.assertEqual(result["run_id"], "run-case-db")
        mock_create_review_queued.assert_called_once()

    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_create_skill_run_clinical_event_routes_general_from_skill_version_runtime_adapter(
        self,
        mock_get_settings,
        mock_create_general_task,
    ) -> None:
        skill_id = self._insert_skill(capability_type="clinical_event")
        self._insert_skill_version(skill_id, runtime_adapter="clinical_event")
        mock_get_settings.return_value.feature_general_engine = True
        mock_create_general_task.return_value = {
            "run_id": "run-event-db",
            "status": "queued",
            "engine_profile": "general_flexible",
        }
        payload = SkillRunCreateRequest(
            skill_id=skill_id,
            general_input={"event_summary": "INR 升高，触发点评"},
        )

        try:
            with get_conn() as conn:
                result = asyncio.run(
                    create_skill_run(
                        conn,
                        payload,
                        user_id="member-1",
                        is_admin=False,
                        role="member",
                    )
                )
        finally:
            self._cleanup_skill(skill_id)

        self.assertEqual(result["runner_scope"], "general")
        self.assertEqual(result["run_id"], "run-event-db")
        mock_create_general_task.assert_called_once()

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    def test_create_skill_run_prescription_json_accepts_inline_json_without_file(
        self,
        mock_create_review_queued,
    ) -> None:
        skill_id = self._insert_skill(capability_type="ppi_medication_review")
        self._insert_skill_version(skill_id, runtime_adapter="clinical_prescription_json")
        mock_create_review_queued.return_value = ("run-ppi-json", "queued")
        payload = SkillRunCreateRequest(
            skill_id=skill_id,
            general_input={"prescription_json": '{"job_id":"job-1","record":{"record_id":"r1","drugs":[{"drug_name":"奥美拉唑"}]}}'},
        )

        try:
            with get_conn() as conn:
                result = asyncio.run(
                    create_skill_run(
                        conn,
                        payload,
                        user_id="member-1",
                        is_admin=False,
                        role="member",
                    )
                )
        finally:
            self._cleanup_skill(skill_id)

        self.assertEqual(result["runner_scope"], "case")
        self.assertEqual(result["run_id"], "run-ppi-json")
        review_payload = mock_create_review_queued.call_args.args[1]
        self.assertEqual(review_payload.file_ids, [])
        self.assertIn("prescription_json", review_payload.runtime_options.skill_run_context["inline_input"])
