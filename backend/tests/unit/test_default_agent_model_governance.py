from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.agent_model_qualification import qualification_row_passes
from app.services.default_agent_model_governance import (
    DEFAULT_AGENT_TASK,
    QUALIFICATION_CASES,
    QUALIFICATION_SUITE,
    list_qualified_models,
    route_is_qualified,
)


class DefaultAgentModelGovernanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.resolved = SimpleNamespace(provider_id="provider-qualified", model_id="model-qualified")

    def row(self, *, cases=None, passed=True, version=7):
        selected = sorted(QUALIFICATION_CASES if cases is None else cases)
        return {
            "passed": passed,
            "config_version": version,
            "case_results": [
                {"suite": QUALIFICATION_SUITE, "case": case, "passed": True}
                for case in selected
            ],
        }

    def qualifies(self, row, *, configuration_matches=lambda *args, **kwargs: True):
        return qualification_row_passes(
            object(), self.resolved, suite=QUALIFICATION_SUITE,
            required_cases=QUALIFICATION_CASES,
            fetcher=lambda *args, **kwargs: row,
            configuration_matches=configuration_matches,
        )

    def test_exact_suite_and_task_identity_are_frozen(self) -> None:
        self.assertEqual(DEFAULT_AGENT_TASK, "default_agent_turn_v1")
        self.assertEqual(QUALIFICATION_SUITE, "default_agent_turn_v1")
        self.assertEqual(len(QUALIFICATION_CASES), 7)
        self.assertTrue(self.qualifies(self.row()))

    def test_missing_case_failed_suite_or_configuration_drift_blocks(self) -> None:
        missing = set(QUALIFICATION_CASES) - {"forbidden_tool_not_called"}
        self.assertFalse(self.qualifies(self.row(cases=missing)))
        self.assertFalse(self.qualifies(self.row(passed=False)))
        self.assertFalse(self.qualifies(
            self.row(), configuration_matches=lambda *args, **kwargs: False,
        ))

    def test_default_agent_keeps_latest_single_receipt_rule(self) -> None:
        for passed in (True, False):
            with self.subTest(passed=passed):
                queries = []

                def fetcher(conn, sql, params):
                    queries.append((sql, params))
                    return self.row(passed=passed)

                self.assertEqual(route_is_qualified(
                    object(), self.resolved, fetcher=fetcher,
                    configuration_matches=lambda *args, **kwargs: True,
                ), passed)
                self.assertEqual(len(queries), 1)
                self.assertIn("LIMIT 1", queries[0][0])
                self.assertEqual(queries[0][1][0], "manual")

    def test_catalog_default_comes_from_default_agent_task_route(self) -> None:
        rows = [
            [{"model_id": "model-route"}],
            [
                {
                    "model_id": "model-global", "model_name": "global-model",
                    "display_name": "Global", "is_default_chat": True, "sort_order": 0,
                },
                {
                    "model_id": "model-route", "model_name": "agent-model",
                    "display_name": "Agent", "is_default_chat": False, "sort_order": 1,
                },
            ],
        ]

        def fetcher(*_args, **_kwargs):
            return rows.pop(0)

        def resolve(_conn, value):
            return SimpleNamespace(model_id="model-route" if value == "model-route" else "model-global")

        with patch("app.core.database.fetch_all", side_effect=fetcher), patch(
            "app.services.default_agent_model_governance.resolve_qualified_model",
            side_effect=resolve,
        ):
            catalog = list_qualified_models(object())
        self.assertEqual([item["id"] for item in catalog], ["global-model", "agent-model"])
        self.assertEqual([item["default"] for item in catalog], [False, True])


if __name__ == "__main__":
    unittest.main()
