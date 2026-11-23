"""Authoring detection data is an admin report, never route permission."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import authoring_model_governance as governance


class AuthoringAdvisoryTests(unittest.TestCase):
    def test_latest_manual_counts_ignore_other_suites_unknown_and_duplicate_cases(self):
        cases = sorted(governance.QUALIFICATION_CASES)
        outcomes = [dict(suite=governance.QUALIFICATION_SUITE, case=c, passed=i != 0) for i, c in enumerate(cases)]
        outcomes += [outcomes[-1], dict(suite="default_agent_turn_v1", case=cases[0], passed=True),
                     dict(suite=governance.QUALIFICATION_SUITE, case="retired_case", passed=True)]
        fetcher = Mock(return_value=[dict(provider_id="provider-1", model_id="model-1", config_version=62, case_results=json.dumps(outcomes), created_at="2026-11-12")])
        conn = object()
        with patch.object(governance, "qualification_model_configuration_matches", return_value=False) as config_matches:
            self.assertEqual(governance.authoring_model_checks(conn, fetcher=fetcher), [
                dict(model_id="model-1", total_cases=6, passed_cases=5, checked_at="2026-11-12", matches_current_config=False)])
        config_matches.assert_called_once_with(conn, provider_id="provider-1", model_id="model-1", qualification_config_version=62)
        sql, params = fetcher.call_args.args[1:]
        self.assertIn("DISTINCT ON (provider_id, model_id)", sql)
        self.assertIn("created_at DESC, health_id DESC", sql)
        self.assertEqual(params[0], "manual")
        self.assertNotIn("passed = true", sql.lower())
        self.assertIn("config_version", sql)

    def test_no_detection_rows_returns_empty_report(self):
        self.assertEqual(governance.authoring_model_checks(object(), fetcher=lambda *args: []), [])

    def test_exact_registry_call_does_not_query_detection_history(self):
        from contextlib import contextmanager
        from app.llm import registry_runtime as runtime
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = dict(model_id="model-1", model_name="qwen3.6-35b-a3b", api_base="https://models.example/v1")

        @contextmanager
        def get_conn():
            yield conn

        resolved = SimpleNamespace(provider_id="provider-1", model_id="model-1", provider_name="provider", api_base="https://models.example/v1", api_key="synthetic", api_base_fingerprint="hash", model_alias="qwen", model_name="qwen3.6-35b-a3b", capability="chat", task_name="general_capability_authoring_v1", config_version=1)
        with patch.object(runtime, "get_conn", get_conn), patch.object(runtime, "effective_model_registry_mode", return_value="true"), \
             patch.object(runtime, "resolve_provider_for_exact_task_route", return_value=resolved), \
             patch.object(runtime, "get_effective_qwen36_thinking_mode", return_value=("provider_default", "default")):
            target = runtime.resolve_exact_chat_completion_target(task_name=resolved.task_name, source_context={}, settings=SimpleNamespace(model_registry_enabled="true"))
        self.assertTrue(target.exact_route)
        self.assertTrue(conn.execute.called)
        self.assertTrue(all("llm_capability_health" not in c.args[0] for c in conn.execute.call_args_list))


if __name__ == "__main__":
    unittest.main()
