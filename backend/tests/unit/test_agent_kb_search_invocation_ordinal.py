from __future__ import annotations

from unittest import TestCase
from unittest.mock import patch

from app.services.agent_default_tool_executor_service import _kb_search_invocation_ordinal


class AgentKbSearchInvocationOrdinalTests(TestCase):
    @patch("app.services.agent_default_tool_executor_service.fetch_all")
    def test_ordinal_is_the_current_persisted_row_position(self, mock_fetch_all) -> None:
        mock_fetch_all.return_value = [
            {"invocation_id": "search-a"},
            {"invocation_id": "search-b"},
        ]

        ordinal = _kb_search_invocation_ordinal(object(), {
            "invocation_id": "search-b",
            "run_id": "run-1",
            "attempt_id": "attempt-1",
            "tool_name": "search_skill_kb",
        })

        self.assertEqual(ordinal, 2)
        self.assertEqual(mock_fetch_all.call_args.args[2], ("run-1", "attempt-1"))

    @patch("app.services.agent_default_tool_executor_service.fetch_all")
    def test_non_search_tool_does_not_query_ledger(self, mock_fetch_all) -> None:
        self.assertIsNone(_kb_search_invocation_ordinal(object(), {
            "tool_name": "list_files",
        }))
        mock_fetch_all.assert_not_called()
