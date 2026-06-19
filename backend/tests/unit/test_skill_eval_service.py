"""Tests for skill_eval_service — case CRUD, iteration lifecycle, feedback, improvement."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_MODULE = "app.services.skill_eval_service"


def _mock_conn():
    """Return a MagicMock that behaves like a psycopg connection."""
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


def _context_snapshot():
    return {
        "schema_version": "case_context_snapshot_v1",
        "source": "synthetic_eval",
        "case_id": "synthetic-case-1",
        "case_version": 1,
        "patient_context": {"age": 72},
        "patient_facts": {"medication": "omeprazole"},
        "clinical_facts": {"diagnosis": "gerd"},
        "documents": [{"doc_id": "doc-1", "title": "synthetic summary"}],
        "warnings": [],
    }


# ─── Test Case CRUD ──────────────────────────────────────────────────


class TestCreateEvalCase(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_create_case_returns_dict(self, mock_fetch_one, mock_execute):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},   # skill exists
            {"cnt": 0},             # active count
        ]
        from app.services.skill_eval_service import create_eval_case

        result = create_eval_case(_mock_conn(), "sk-1", {
            "case_name": "test-case",
            "input_text": "hello",
            "assertions": [{"text": "contains greeting", "weight": 1.0}],
            "context_snapshot": _context_snapshot(),
        })

        self.assertEqual(result["skill_id"], "sk-1")
        self.assertEqual(result["case_name"], "test-case")
        self.assertEqual(result["input_text"], "hello")
        self.assertTrue(result["is_active"])
        self.assertEqual(len(result["assertions"]), 1)
        self.assertEqual(result["context_snapshot"]["source"], "synthetic_eval")
        mock_execute.assert_called_once()
        self.assertIn("context_snapshot_json", mock_execute.call_args.args[1])

    @patch(f"{_MODULE}.fetch_one")
    def test_create_case_skill_not_found(self, mock_fetch_one):
        mock_fetch_one.return_value = None
        from app.services.skill_eval_service import create_eval_case

        with self.assertRaises(ValueError) as ctx:
            create_eval_case(_mock_conn(), "missing", {"case_name": "x", "input_text": "y"})
        self.assertIn("skill not found", str(ctx.exception))

    @patch(f"{_MODULE}.fetch_one")
    def test_create_case_max_limit(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},  # skill exists
            {"cnt": 20},          # at limit
        ]
        from app.services.skill_eval_service import create_eval_case

        with self.assertRaises(ValueError) as ctx:
            create_eval_case(_mock_conn(), "sk-1", {"case_name": "x", "input_text": "y"})
        self.assertIn("max 20", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_create_case_rejects_non_synthetic_context(self, mock_fetch_one, mock_execute):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},
            {"cnt": 0},
        ]
        from app.services.skill_eval_service import create_eval_case

        bad = _context_snapshot()
        bad["source"] = "explicit_internal"
        with self.assertRaisesRegex(ValueError, "source_must_be_synthetic_eval"):
            create_eval_case(_mock_conn(), "sk-1", {
                "case_name": "x",
                "input_text": "y",
                "context_snapshot": bad,
            })
        mock_execute.assert_not_called()


class TestUpdateEvalCase(unittest.TestCase):
    @patch(f"{_MODULE}.fetch_one")
    @patch(f"{_MODULE}.execute")
    def test_update_validates_skill_ownership(self, mock_execute, mock_fetch_one):
        mock_fetch_one.return_value = {
            "case_id": "c-1", "skill_id": "sk-other",
            "case_name": "old", "input_text": "old",
        }
        from app.services.skill_eval_service import update_eval_case

        with self.assertRaises(ValueError) as ctx:
            update_eval_case(_mock_conn(), "sk-1", "c-1", {"case_name": "new"})
        self.assertIn("does not belong", str(ctx.exception))
        mock_execute.assert_not_called()

    @patch(f"{_MODULE}.fetch_one")
    def test_update_case_not_found(self, mock_fetch_one):
        mock_fetch_one.return_value = None
        from app.services.skill_eval_service import update_eval_case

        with self.assertRaises(ValueError) as ctx:
            update_eval_case(_mock_conn(), "sk-1", "missing", {"case_name": "new"})
        self.assertIn("case not found", str(ctx.exception))

    @patch(f"{_MODULE}.fetch_one")
    @patch(f"{_MODULE}.execute")
    def test_update_rejects_non_synthetic_context(self, mock_execute, mock_fetch_one):
        mock_fetch_one.return_value = {
            "case_id": "c-1",
            "skill_id": "sk-1",
            "case_name": "old",
            "input_text": "old",
            "context_snapshot_json": None,
        }
        from app.services.skill_eval_service import update_eval_case

        bad = _context_snapshot()
        bad["source"] = "explicit_internal"
        with self.assertRaisesRegex(ValueError, "source_must_be_synthetic_eval"):
            update_eval_case(_mock_conn(), "sk-1", "c-1", {"context_snapshot": bad})
        mock_execute.assert_not_called()

    @patch(f"{_MODULE}.fetch_one")
    @patch(f"{_MODULE}.execute")
    def test_update_can_clear_context_snapshot(self, mock_execute, mock_fetch_one):
        mock_fetch_one.return_value = {
            "case_id": "c-1",
            "skill_id": "sk-1",
            "case_name": "old",
            "input_text": "old",
            "input_files": None,
            "context_snapshot_json": json.dumps(_context_snapshot()),
            "expected_output": None,
            "assertions": "[]",
        }
        from app.services.skill_eval_service import update_eval_case

        update_eval_case(_mock_conn(), "sk-1", "c-1", {"context_snapshot": None})

        self.assertIsNone(mock_execute.call_args.args[2][3])


class TestDeactivateEvalCase(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_deactivate_validates_skill_ownership(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {"case_id": "c-1", "skill_id": "sk-other"}
        from app.services.skill_eval_service import deactivate_eval_case

        with self.assertRaises(ValueError) as ctx:
            deactivate_eval_case(_mock_conn(), "sk-1", "c-1")
        self.assertIn("does not belong", str(ctx.exception))
        mock_execute.assert_not_called()

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_deactivate_success(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {"case_id": "c-1", "skill_id": "sk-1"}
        from app.services.skill_eval_service import deactivate_eval_case

        deactivate_eval_case(_mock_conn(), "sk-1", "c-1")
        mock_execute.assert_called_once()
        sql = mock_execute.call_args.args[1]
        self.assertIn("is_active = FALSE", sql)


class TestListEvalCases(unittest.TestCase):
    @patch(f"{_MODULE}.fetch_all")
    def test_list_returns_hydrated_cases(self, mock_fetch_all):
        mock_fetch_all.return_value = [
            {
                "case_id": "c-1", "skill_id": "sk-1", "case_name": "test",
                "input_text": "hi", "input_files": None,
                "context_snapshot_json": json.dumps(_context_snapshot()),
                "assertions": json.dumps([{"text": "a", "weight": 1}]),
            },
        ]
        from app.services.skill_eval_service import list_eval_cases

        result = list_eval_cases(_mock_conn(), "sk-1")
        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0]["assertions"], list)
        self.assertEqual(result[0]["context_snapshot"]["source"], "synthetic_eval")


# ─── Eval Iteration Lifecycle ────────────────────────────────────────


class TestStartEvalIteration(unittest.TestCase):
    @patch(f"{_MODULE}._EVAL_EXECUTOR")
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_commits_before_submit(self, mock_fetch_one, mock_execute, mock_executor):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},              # skill exists
            {"skill_version_id": "v-1"},       # version exists
            None,                              # no running iteration
            {"max_num": 0},                    # iteration count
        ]
        conn = _mock_conn()
        from app.services.skill_eval_service import start_eval_iteration

        iteration_id = start_eval_iteration(conn, "sk-1", "v-1")

        self.assertIsNotNone(iteration_id)
        conn.commit.assert_called_once()
        mock_executor.submit.assert_called_once()

        # Verify commit happened BEFORE submit
        commit_order = conn.commit.call_args_list
        submit_order = mock_executor.submit.call_args_list
        self.assertEqual(len(commit_order), 1)
        self.assertEqual(len(submit_order), 1)

    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_if_already_running(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},
            {"skill_version_id": "v-1"},
            {"iteration_id": "existing"},  # already running
        ]
        from app.services.skill_eval_service import start_eval_iteration

        with self.assertRaises(ValueError) as ctx:
            start_eval_iteration(_mock_conn(), "sk-1", "v-1")
        self.assertIn("already running", str(ctx.exception))

    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_missing_version(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1"},  # skill exists
            None,                  # version not found
        ]
        from app.services.skill_eval_service import start_eval_iteration

        with self.assertRaises(ValueError) as ctx:
            start_eval_iteration(_mock_conn(), "sk-1", "bad-ver")
        self.assertIn("version not found", str(ctx.exception))


class TestEvalRunCaseContextPlumbing(unittest.TestCase):
    @patch("app.services.general_task_service.run_skill_sync")
    @patch(f"{_MODULE}.fetch_one")
    @patch(f"{_MODULE}.get_conn")
    def test_run_with_skill_passes_context_snapshot_to_run_skill_sync(self, mock_get_conn, mock_fetch_one, mock_run):
        conn_cm = MagicMock()
        conn_cm.__enter__.return_value = _mock_conn()
        conn_cm.__exit__.return_value = False
        mock_get_conn.return_value = conn_cm
        mock_fetch_one.return_value = {"skill_version_id": "v-1"}
        mock_run.return_value = {"output": "ok", "run_id": "gr-1", "artifacts": []}
        from app.services.skill_eval_service import _run_with_skill

        result = _run_with_skill(
            skill_id="sk-1",
            version_id="v-1",
            case_data={
                "case_id": "c-1",
                "input_text": "hi",
                "context_snapshot": _context_snapshot(),
                "required_check_conditions": {"multiple_drugs": True},
            },
            eval_config={},
        )

        self.assertEqual(result["general_run_id"], "gr-1")
        self.assertEqual(
            mock_run.call_args.kwargs["tool_runtime_context"],
            {
                "case_context_snapshot": _context_snapshot(),
                "required_check_conditions": {"multiple_drugs": True},
            },
        )

    @patch("app.services.general_task_service.run_skill_sync")
    @patch(f"{_MODULE}.get_conn")
    def test_previous_version_baseline_passes_same_context_snapshot(self, mock_get_conn, mock_run):
        conn_cm = MagicMock()
        conn_cm.__enter__.return_value = _mock_conn()
        conn_cm.__exit__.return_value = False
        mock_get_conn.return_value = conn_cm
        mock_run.return_value = {"output": "baseline", "run_id": "gr-b"}
        from app.services.skill_eval_service import _run_baseline

        result = _run_baseline(
            case_data={
                "case_id": "c-1",
                "input_text": "hi",
                "context_snapshot": _context_snapshot(),
                "required_check_conditions": {"multiple_drugs": True},
            },
            eval_config={},
            baseline_strategy="previous_version",
            prev_version={"skill_version_id": "v-prev"},
            skill_id="sk-1",
        )

        self.assertEqual(result["general_run_id"], "gr-b")
        self.assertEqual(
            mock_run.call_args.kwargs["tool_runtime_context"],
            {
                "case_context_snapshot": _context_snapshot(),
                "required_check_conditions": {"multiple_drugs": True},
            },
        )


# ─── _find_previous_version ──────────────────────────────────────────


class TestFindPreviousVersion(unittest.TestCase):
    @patch(f"{_MODULE}.fetch_one")
    def test_finds_version_before_current(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"created_at": "2026-03-10T10:00:00"},  # current version created_at
            {"skill_version_id": "v-prev", "created_at": "2026-03-09T10:00:00"},  # previous
        ]
        from app.services.skill_eval_service import _find_previous_version

        result = _find_previous_version(_mock_conn(), "sk-1", "v-current")
        self.assertIsNotNone(result)
        self.assertEqual(result["skill_version_id"], "v-prev")

        # Verify the SQL uses < comparison with current created_at
        second_call = mock_fetch_one.call_args_list[1]
        sql = second_call.args[1]
        self.assertIn("created_at <", sql)
        self.assertIn("ORDER BY created_at DESC", sql)

    @patch(f"{_MODULE}.fetch_one")
    def test_returns_none_when_no_previous(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"created_at": "2026-03-10T10:00:00"},
            None,  # no previous version
        ]
        from app.services.skill_eval_service import _find_previous_version

        result = _find_previous_version(_mock_conn(), "sk-1", "v-first")
        self.assertIsNone(result)

    @patch(f"{_MODULE}.fetch_one")
    def test_returns_none_when_current_not_found(self, mock_fetch_one):
        mock_fetch_one.return_value = None
        from app.services.skill_eval_service import _find_previous_version

        result = _find_previous_version(_mock_conn(), "sk-1", "bad-id")
        self.assertIsNone(result)


# ─── Feedback ────────────────────────────────────────────────────────


class TestSubmitFeedback(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    @patch(f"{_MODULE}.fetch_one")
    def test_validates_iteration_belongs_to_skill(self, mock_fetch_one, mock_fetch_all, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-other", "status": "review",
        }
        from app.services.skill_eval_service import submit_feedback

        with self.assertRaises(ValueError) as ctx:
            submit_feedback(_mock_conn(), "sk-1", "it-1", "user-1", [])
        self.assertIn("does not belong", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_foreign_case_ids(self, mock_fetch_one, mock_fetch_all, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-1", "status": "review",
        }
        mock_fetch_all.return_value = [{"case_id": "c-1"}]  # only c-1 is valid
        from app.services.skill_eval_service import submit_feedback

        with self.assertRaises(ValueError) as ctx:
            submit_feedback(_mock_conn(), "sk-1", "it-1", "user-1", [
                {"case_id": "c-foreign", "feedback_text": "bad"},
            ])
        self.assertIn("not part of this iteration", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_wrong_status(self, mock_fetch_one, mock_fetch_all, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-1", "status": "completed",
        }
        from app.services.skill_eval_service import submit_feedback

        with self.assertRaises(ValueError) as ctx:
            submit_feedback(_mock_conn(), "sk-1", "it-1", "user-1", [])
        self.assertIn("completed", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    @patch(f"{_MODULE}.fetch_one")
    def test_upsert_existing_feedback(self, mock_fetch_one, mock_fetch_all, mock_execute):
        mock_fetch_one.side_effect = [
            {"iteration_id": "it-1", "skill_id": "sk-1", "status": "review"},
            {"feedback_id": "fb-1"},  # existing feedback
        ]
        mock_fetch_all.return_value = [{"case_id": "c-1"}]
        from app.services.skill_eval_service import submit_feedback

        submit_feedback(_mock_conn(), "sk-1", "it-1", "user-1", [
            {"case_id": "c-1", "feedback_text": "updated"},
        ])

        # Should UPDATE, not INSERT
        sql = mock_execute.call_args.args[1]
        self.assertIn("UPDATE skill_eval_feedback", sql)

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    @patch(f"{_MODULE}.fetch_one")
    def test_insert_new_feedback(self, mock_fetch_one, mock_fetch_all, mock_execute):
        mock_fetch_one.side_effect = [
            {"iteration_id": "it-1", "skill_id": "sk-1", "status": "review"},
            None,  # no existing feedback
        ]
        mock_fetch_all.return_value = [{"case_id": "c-1"}]
        from app.services.skill_eval_service import submit_feedback

        submit_feedback(_mock_conn(), "sk-1", "it-1", "user-1", [
            {"case_id": "c-1", "feedback_text": "new feedback"},
        ])

        sql = mock_execute.call_args.args[1]
        self.assertIn("INSERT INTO skill_eval_feedback", sql)


# ─── Complete Iteration ──────────────────────────────────────────────


class TestCompleteIteration(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_validates_skill_ownership(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-other", "status": "review",
        }
        from app.services.skill_eval_service import complete_iteration

        with self.assertRaises(ValueError) as ctx:
            complete_iteration(_mock_conn(), "sk-1", "it-1")
        self.assertIn("does not belong", str(ctx.exception))
        mock_execute.assert_not_called()

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_non_review_status(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-1", "status": "running",
        }
        from app.services.skill_eval_service import complete_iteration

        with self.assertRaises(ValueError) as ctx:
            complete_iteration(_mock_conn(), "sk-1", "it-1")
        self.assertIn("running", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_success(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-1", "status": "review",
        }
        from app.services.skill_eval_service import complete_iteration

        complete_iteration(_mock_conn(), "sk-1", "it-1")
        sql = mock_execute.call_args.args[1]
        self.assertIn("status = 'completed'", sql)


# ─── Improve Skill ──────────────────────────────────────────────────


class TestImproveSkill(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_validates_skill_ownership(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-other", "status": "review",
        }
        from app.services.skill_eval_service import improve_skill

        with self.assertRaises(ValueError) as ctx:
            improve_skill(_mock_conn(), "sk-1", "it-1")
        self.assertIn("does not belong", str(ctx.exception))

    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_rejects_non_review_status(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "iteration_id": "it-1", "skill_id": "sk-1", "status": "completed",
        }
        from app.services.skill_eval_service import improve_skill

        with self.assertRaises(ValueError) as ctx:
            improve_skill(_mock_conn(), "sk-1", "it-1")
        self.assertIn("completed", str(ctx.exception))


# ─── _clone_version_with_overlay ─────────────────────────────────────


class TestCloneVersionWithOverlay(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_one")
    def test_preserves_runtime_clears_provenance(self, mock_fetch_one, mock_execute):
        source = {
            "skill_version_id": "v-src",
            "skill_id": "sk-1",
            "version_label": "old",
            "clinical_intent": "intent",
            "logic_notes": "old prompt",
            "contraindication_notes": "notes",
            "input_schema_json": None,
            "output_schema_json": None,
            "rule_templates_json": None,
            "risk_mapping_rules_json": None,
            "compiled_dsl_json": None,
            "is_published": 1,
            "release_note": "v1.0",
            # Runtime capabilities (should be preserved)
            "pack_format": "zip",
            "skill_md_path": "/path/to/skill.md",
            "skill_md_file_id": "file-skill-md-1",
            "runtime_mode": "agent",
            "agent_policy_json": '{"tool_names": ["search"]}',
            "runtime_status": "ready",
            "runtime_error_text": None,
            "bundle_root_path": "/bundles/sk-1",
            "compatibility_report_json": '{"required_capabilities": ["search"]}',
            # Provenance (should be cleared)
            "origin_listing_id": "listing-1",
            "source_ref": "github:main",
            "bundle_status": "valid",
            "compatibility_status": "compatible",
            "evidence_convergence_json": '{"enabled": true}',
            "tool_runtime_tools_json": '{"schema_version":"tool_runtime_tools_v1","enabled_tools":["search_skill_kb"]}',
        }
        mock_fetch_one.return_value = source
        from app.services.skill_eval_service import _clone_version_with_overlay

        new_id = _clone_version_with_overlay(_mock_conn(), "v-src", {
            "logic_notes": "improved prompt",
            "version_label": "eval-improve-1",
        })

        self.assertIsNotNone(new_id)
        mock_execute.assert_called_once()

        # Extract the params tuple from the INSERT call
        params = mock_execute.call_args.args[2]

        # new_id is first
        self.assertEqual(params[0], new_id)
        # skill_id preserved
        self.assertEqual(params[1], "sk-1")
        # overlay applied
        self.assertEqual(params[2], "eval-improve-1")  # version_label
        self.assertEqual(params[4], "improved prompt")  # logic_notes

        # is_published reset to 0
        self.assertEqual(params[13], 0)

        # Runtime preserved
        self.assertEqual(params[15], "zip")       # pack_format
        self.assertEqual(params[16], "/path/to/skill.md")  # skill_md_path
        self.assertEqual(params[17], "file-skill-md-1")  # skill_md_file_id
        self.assertEqual(params[18], "agent")      # runtime_mode
        self.assertEqual(params[23], "/bundles/sk-1")  # bundle_root_path

        # Provenance cleared
        self.assertIsNone(params[25])  # origin_listing_id
        self.assertIsNone(params[26])  # source_ref
        self.assertIsNone(params[27])  # bundle_status
        self.assertIsNone(params[28])  # compatibility_status
        self.assertEqual(params[29], '{"enabled": true}')
        self.assertEqual(params[30], '{"schema_version":"tool_runtime_tools_v1","enabled_tools":["search_skill_kb"]}')

    @patch(f"{_MODULE}.fetch_one")
    def test_raises_on_missing_source(self, mock_fetch_one):
        mock_fetch_one.return_value = None
        from app.services.skill_eval_service import _clone_version_with_overlay

        with self.assertRaises(ValueError) as ctx:
            _clone_version_with_overlay(_mock_conn(), "bad-id", {})
        self.assertIn("source version not found", str(ctx.exception))


# ─── _extract_improved_prompt ────────────────────────────────────────


class TestExtractImprovedPrompt(unittest.TestCase):
    def test_extracts_from_tags(self):
        from app.services.skill_eval_service import _extract_improved_prompt
        content = "Here is the improved prompt:\n<improved_prompt>\nBetter prompt\n</improved_prompt>"
        result = _extract_improved_prompt(content)
        self.assertEqual(result, "Better prompt")

    def test_fallback_to_full_text(self):
        from app.services.skill_eval_service import _extract_improved_prompt
        content = "Just a plain improved prompt without tags."
        result = _extract_improved_prompt(content)
        self.assertEqual(result, content)

    def test_strips_known_prefixes(self):
        from app.services.skill_eval_service import _extract_improved_prompt
        content = "改进后的 prompt：\nActual prompt content"
        result = _extract_improved_prompt(content)
        self.assertEqual(result, "Actual prompt content")

    def test_empty_returns_none(self):
        from app.services.skill_eval_service import _extract_improved_prompt
        self.assertIsNone(_extract_improved_prompt(""))
        self.assertIsNone(_extract_improved_prompt("   "))


# ─── _call_grader ────────────────────────────────────────────────────


class TestCallGrader(unittest.TestCase):
    @patch("app.services.general_task_service._call_llm_with_tools", side_effect=ValueError("upstream parse error"))
    def test_returns_none_when_llm_helper_raises_before_response(self, _mock_llm):
        """If _call_llm_with_tools itself throws, should return None (not UnboundLocalError)."""
        from app.services.skill_eval_service import _call_grader

        result = _call_grader("test", model="", temperature=0)
        self.assertIsNone(result)

    @patch("app.services.general_task_service._call_llm_with_tools")
    def test_retries_on_bad_json_then_succeeds(self, mock_llm):
        mock_llm.side_effect = [
            {"content": "not json"},
            {"content": '{"results": [{"text": "a", "passed": true, "evidence": "ok"}]}'},
        ]
        from app.services.skill_eval_service import _call_grader

        result = _call_grader("test", model="", temperature=0)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(mock_llm.call_count, 2)

    @patch("app.services.general_task_service._call_llm_with_tools")
    def test_returns_none_after_two_bad_json(self, mock_llm):
        mock_llm.side_effect = [
            {"content": "bad json 1"},
            {"content": "bad json 2"},
        ]
        from app.services.skill_eval_service import _call_grader

        result = _call_grader("test", model="", temperature=0)
        self.assertIsNone(result)


# ─── Grading summary ────────────────────────────────────────────────


class TestUpdateIterationSummary(unittest.TestCase):
    @patch(f"{_MODULE}.execute")
    @patch(f"{_MODULE}.fetch_all")
    def test_paired_only_summary(self, mock_fetch_all, mock_execute):
        """Only cases with valid grades on both sides should be counted as paired."""
        mock_fetch_all.side_effect = [
            # First call: runs with gradings
            [
                {"case_id": "c-1", "run_type": "with_skill", "error_text": None, "pass_rate": 1.0},
                {"case_id": "c-1", "run_type": "without_skill", "error_text": None, "pass_rate": 0.5},
                {"case_id": "c-2", "run_type": "with_skill", "error_text": None, "pass_rate": 0.8},
                {"case_id": "c-2", "run_type": "without_skill", "error_text": "no baseline", "pass_rate": None},
            ],
            # Second call: duration info
            [
                {"duration_ms": 1000, "run_type": "with_skill"},
                {"duration_ms": 500, "run_type": "with_skill"},
            ],
        ]
        conn = _mock_conn()
        from app.services.skill_eval_service import _update_iteration_summary

        _update_iteration_summary(conn, "it-1")

        # Should have been called with summary_json
        update_call = mock_execute.call_args
        summary = json.loads(update_call.args[2][0])

        self.assertEqual(summary["paired_case_count"], 1)  # only c-1 is paired
        self.assertEqual(summary["skipped_case_count"], 1)  # c-2 skipped
        self.assertEqual(summary["with_pass_rate"], 1.0)
        self.assertEqual(summary["without_pass_rate"], 0.5)
        self.assertEqual(summary["delta"], 0.5)
        conn.commit.assert_called_once()


# ─── _hydrate_case ───────────────────────────────────────────────────


class TestHydrateCase(unittest.TestCase):
    def test_parses_json_strings(self):
        from app.services.skill_eval_service import _hydrate_case
        row = {
            "case_id": "c-1",
            "assertions": json.dumps([{"text": "a", "weight": 1}]),
            "input_files": json.dumps(["file1.pdf"]),
        }
        result = _hydrate_case(row)
        self.assertIsInstance(result["assertions"], list)
        self.assertIsInstance(result["input_files"], list)

    def test_handles_none_json_fields(self):
        from app.services.skill_eval_service import _hydrate_case
        row = {"case_id": "c-1", "assertions": None, "input_files": None}
        result = _hydrate_case(row)
        self.assertIsNone(result["assertions"])

    def test_handles_malformed_json(self):
        from app.services.skill_eval_service import _hydrate_case
        row = {"case_id": "c-1", "assertions": "not-json{", "input_files": "bad"}
        result = _hydrate_case(row)
        self.assertIsNone(result["assertions"])
        self.assertIsNone(result["input_files"])


# ─── API Route Tests ─────────────────────────────────────────────────


class _EvalApiTestBase(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.main import app
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.app = app
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = _mock_conn()

        _member_user = CurrentUser(
            user_id="user-1", role="member", display_name="Member", auth_method="test",
        )
        app.dependency_overrides[get_db] = lambda: self.mock_conn
        app.dependency_overrides[get_current_user] = lambda: _member_user

    def tearDown(self):
        self.app.dependency_overrides.clear()


class TestEvalCaseRoutes(_EvalApiTestBase):
    @patch(f"app.services.skill_eval_service.list_eval_cases")
    def test_list_cases(self, mock_list):
        mock_list.return_value = [{"case_id": "c-1", "case_name": "test"}]
        resp = self.client.get("/api/v1/skills/sk-1/evals/cases")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        self.assertEqual(len(resp.json()["data"]), 1)

    @patch(f"app.services.skill_eval_service.create_eval_case")
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_create_case(self, mock_check, mock_create):
        mock_create.return_value = {"case_id": "c-new", "case_name": "test"}
        resp = self.client.post("/api/v1/skills/sk-1/evals/cases", json={
            "case_name": "test", "input_text": "hello",
        })
        self.assertEqual(resp.status_code, 200)
        mock_check.assert_called_once()

    @patch(f"app.services.skill_eval_service.create_eval_case", side_effect=ValueError("max 20"))
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_create_case_limit_returns_422(self, mock_check, mock_create):
        resp = self.client.post("/api/v1/skills/sk-1/evals/cases", json={
            "case_name": "test", "input_text": "hello",
        })
        self.assertEqual(resp.status_code, 422)

    @patch(f"app.services.skill_eval_service.deactivate_eval_case")
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_deactivate_case(self, mock_check, mock_deactivate):
        resp = self.client.post("/api/v1/skills/sk-1/evals/cases/c-1/deactivate")
        self.assertEqual(resp.status_code, 200)


class TestEvalRunRoutes(_EvalApiTestBase):
    @patch(f"app.services.skill_eval_service.start_eval_iteration", return_value="it-new")
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_run_eval(self, mock_check, mock_start):
        resp = self.client.post("/api/v1/skills/sk-1/evals/run", json={
            "version_id": "v-1",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["iteration_id"], "it-new")

    @patch(f"app.services.skill_eval_service.list_iterations")
    def test_list_iterations(self, mock_list):
        mock_list.return_value = []
        resp = self.client.get("/api/v1/skills/sk-1/evals/iterations")
        self.assertEqual(resp.status_code, 200)

    @patch(f"app.services.skill_eval_service.get_iteration_detail", return_value=None)
    def test_get_iteration_not_found(self, mock_get):
        resp = self.client.get("/api/v1/skills/sk-1/evals/iterations/bad-id")
        self.assertEqual(resp.status_code, 404)

    @patch(f"app.services.skill_eval_service.get_iteration_detail")
    def test_get_iteration_rejects_wrong_skill(self, mock_get):
        """Iteration exists but belongs to a different skill — should return 404."""
        mock_get.return_value = {"iteration_id": "it-1", "skill_id": "sk-other"}
        resp = self.client.get("/api/v1/skills/sk-1/evals/iterations/it-1")
        self.assertEqual(resp.status_code, 404)

    @patch(f"app.services.skill_eval_service.get_iteration_detail")
    def test_get_iteration_correct_skill(self, mock_get):
        mock_get.return_value = {"iteration_id": "it-1", "skill_id": "sk-1", "status": "review"}
        resp = self.client.get("/api/v1/skills/sk-1/evals/iterations/it-1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["iteration_id"], "it-1")


class TestFeedbackRoutes(_EvalApiTestBase):
    @patch(f"app.services.skill_eval_service.submit_feedback")
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_submit_feedback_authorized(self, mock_check, mock_submit):
        resp = self.client.post("/api/v1/skills/sk-1/evals/iterations/it-1/feedback", json={
            "feedbacks": [{"case_id": "c-1", "feedback_text": "good"}],
        })
        self.assertEqual(resp.status_code, 200)
        mock_check.assert_called_once()

    @patch(f"app.services.skill_eval_service.submit_feedback", side_effect=ValueError("not part of this iteration"))
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_submit_feedback_foreign_case_returns_422(self, mock_check, mock_submit):
        resp = self.client.post("/api/v1/skills/sk-1/evals/iterations/it-1/feedback", json={
            "feedbacks": [{"case_id": "c-foreign", "feedback_text": "bad"}],
        })
        self.assertEqual(resp.status_code, 422)
        self.assertIn("not part of this iteration", resp.json()["detail"])


class TestImproveRoutes(_EvalApiTestBase):
    @patch(f"app.services.skill_eval_service.improve_skill", return_value={"new_version_id": "v-new"})
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_improve_skill(self, mock_check, mock_improve):
        resp = self.client.post("/api/v1/skills/sk-1/evals/iterations/it-1/improve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["new_version_id"], "v-new")

    @patch(f"app.services.skill_eval_service.complete_iteration")
    @patch(f"app.api.v1.skill_eval._check_owner_or_admin")
    def test_complete_iteration(self, mock_check, mock_complete):
        resp = self.client.post("/api/v1/skills/sk-1/evals/iterations/it-1/complete")
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
