from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from app.services.trace_view_service import (
    PHASE1_TRACE_VERSION,
    build_general_run_trace_payload,
    build_review_run_trace_payload,
    parse_review_run_trace_view,
)


class TestPhase1TraceHelpers(unittest.TestCase):
    def test_build_general_trace_payload_keeps_agent_and_workflow(self):
        payload = build_general_run_trace_payload(
            runtime_mode="workflow",
            agent_trace={"tool_calls": []},
            workflow_trace=[{"node_id": "n1", "status": "success"}],
            warnings=["warn-1"],
        )
        self.assertEqual(payload["trace_version"], PHASE1_TRACE_VERSION)
        self.assertEqual(payload["run_type"], "general")
        self.assertIn("agent_trace", payload)
        self.assertIn("workflow_trace", payload)

    def test_parse_review_trace_view_falls_back_to_audit_trace(self):
        payload, version = parse_review_run_trace_view(
            {"trace_json": None, "trace_version": None},
            audit_row={"retrieval_trace_json": json.dumps([{"finding_id": "f-1"}])},
        )
        self.assertEqual(version, PHASE1_TRACE_VERSION)
        assert payload is not None
        self.assertEqual(payload["retrieval_trace"][0]["finding_id"], "f-1")

    def test_build_review_trace_payload_captures_flags(self):
        payload = build_review_run_trace_payload(
            retrieval_trace=[{"finding_id": "f-1"}],
            flags={"blocked": False},
            errors=["oops"],
        )
        self.assertEqual(payload["trace_version"], PHASE1_TRACE_VERSION)
        self.assertEqual(payload["run_type"], "review")
        self.assertEqual(payload["flags"]["blocked"], False)


class TestPhase1TraceIntegration(unittest.TestCase):
    @patch("app.services.general_task_service.list_general_run_events", return_value=[])
    @patch("app.services.general_task_service.fetch_one")
    def test_get_general_task_prefers_unified_trace_json(self, mock_fetch_one, _mock_events):
        from app.services.general_task_service import get_general_task

        mock_fetch_one.return_value = {
            "run_id": "run-1",
            "skill_id": "workflow-skill",
            "user_id": "user-1",
            "status": "success",
            "engine_profile": "general_flexible",
            "runtime_mode": "workflow",
            "execution_protocol": "code_block_v1",
            "output": "final output",
            "error_text": None,
            "error_stage": None,
            "output_artifacts_json": json.dumps([]),
            "warnings_json": json.dumps([]),
            "agent_trace_json": None,
            "workflow_trace_json": None,
            "trace_json": json.dumps(
                {
                    "trace_version": PHASE1_TRACE_VERSION,
                    "run_type": "general",
                    "runtime_mode": "workflow",
                    "workflow_trace": [{"node_id": "skill_1", "status": "success"}],
                }
            ),
            "trace_version": PHASE1_TRACE_VERSION,
            "started_at": "2026-03-30T00:00:00Z",
            "ended_at": "2026-03-30T00:00:01Z",
            "duration_ms": 1000,
            "created_at": "2026-03-30T00:00:00Z",
        }

        result = get_general_task(MagicMock(), "run-1")

        self.assertEqual(result["trace_version"], PHASE1_TRACE_VERSION)
        self.assertEqual(result["workflow_trace"][0]["node_id"], "skill_1")

    @patch("app.services.review_service._build_doctor_report", return_value={})
    @patch("app.services.review_service._derive_clinical_outcome", return_value="ok")
    @patch("app.services.review_service.fetch_all", return_value=[])
    @patch("app.services.review_service.fetch_one")
    @patch("app.services.review_access_policy.check_review_read_access", return_value=None)
    def test_get_review_detail_exposes_unified_trace(
        self,
        _mock_acl,
        mock_fetch_one,
        _mock_fetch_all,
        _mock_outcome,
        _mock_report,
    ):
        from app.services.review_service import get_review_detail

        mock_fetch_one.side_effect = [
            {
                "run_id": "run-1",
                "case_id": "case-1",
                "review_types_json": '["stroke_medication_review"]',
                "status": "blocked",
                "final_outcome": "normal",
                "overall_risk_level": None,
                "overall_summary": None,
                "error_text": None,
                "warning_text": None,
                "trace_json": json.dumps(
                    {
                        "trace_version": PHASE1_TRACE_VERSION,
                        "run_type": "review",
                        "retrieval_trace": [{"finding_id": "f-1"}],
                    }
                ),
                "trace_version": PHASE1_TRACE_VERSION,
                "platform_context_json": None,
                "created_at": "2026-04-12T00:00:00Z",
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "owner_user_id": "system",
                "visibility_scope": "user",
                "approval_status": "none",
                "department_id": None,
            },
            {
                "case_name": "Case 1",
                "patient_id_masked": "p-1",
            },
            None,
        ]

        detail = get_review_detail(MagicMock(), "run-1")

        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["trace_version"], PHASE1_TRACE_VERSION)
        self.assertEqual(detail["trace"]["retrieval_trace"][0]["finding_id"], "f-1")

    def test_normalize_general_run_detail_keeps_trace_top_level_only(self):
        from app.services.skill_run_router_service import _normalize_general_run_detail

        detail = _normalize_general_run_detail(
            {
                "run_id": "run-1",
                "status": "success",
                "skill_id": "skill-1",
                "output": "done",
                "artifacts": [{"path": "/tmp/out.txt"}],
                "warnings": ["warn-1"],
                "trace": {"workflow_trace": [{"node_id": "n-1"}]},
                "workflow_trace": [{"node_id": "n-1"}],
                "trace_version": PHASE1_TRACE_VERSION,
                "events": [],
            },
            {"capability_type": "utility"},
        )

        self.assertNotIn("trace", detail["analysis_result"])
        self.assertNotIn("workflow_trace", detail["analysis_result"])
        self.assertEqual(detail["trace"]["workflow_trace"][0]["node_id"], "n-1")
        self.assertEqual(detail["trace_version"], PHASE1_TRACE_VERSION)

    @patch("app.graph.nodes.audit_persist.execute")
    @patch("app.graph.nodes.audit_persist.build_audit_payload")
    def test_audit_persist_writes_review_trace_on_success(
        self,
        mock_build_audit_payload,
        mock_execute,
    ):
        from app.graph.nodes.audit_persist import audit_persist

        mock_build_audit_payload.return_value = {
            "skill_version_bundle": {"versions": ["v1"]},
            "kb_snapshot_id": "kb-1",
            "model_name": "legacy-model-x",
            "model_version": "2026-04",
            "prompt_hash": "hash-1",
            "retrieval_trace": [{"finding_id": "f-1"}],
            "final_report_hash": "rep-1",
        }
        state = {
            "run_id": "run-1",
            "report": {"findings": [{"evidence": [{"source_scope": "kb"}]}]},
            "retrieval_trace": [{"finding_id": "f-1"}],
            "skill_versions_used": ["v1"],
            "llm_events": [{"task": "run_reasoning_units"}],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False},
        }

        audit_persist(state, MagicMock())

        update_calls = [call for call in mock_execute.call_args_list if "UPDATE review_runs" in call.args[1]]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0].args[2][1], PHASE1_TRACE_VERSION)
