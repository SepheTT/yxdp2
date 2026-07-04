from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts import default_agent_kb_grounding_smoke as smoke  # noqa: E402


def _messages(payload: dict, assistant_text: str) -> list[dict]:
    return [
        {
            "seq": 1,
            "role": "assistant",
            "tool_name": "default_agent",
            "tool_result_json": payload,
            "content": "",
        },
        {
            "seq": 2,
            "role": "assistant",
            "tool_name": None,
            "tool_result_json": None,
            "content": assistant_text,
        },
    ]


def _payload(*, audit: dict | None, tool_error: bool = False) -> dict:
    steps = [{"step": 1, "tool": "search_skill_kb", "status": "error" if tool_error else "done"}]
    if audit:
        steps.append({"step": "kb_citation_audit", **audit})
    return {
        "_source": "default_agent_chat",
        "run_id": "run-1",
        "warnings": [],
        "trace": {"steps": steps},
    }


class TestDefaultAgentKbGroundingSmoke(unittest.TestCase):
    def _receipt(self, scenario: smoke.SmokeScenario, payload: dict, assistant_text: str) -> dict:
        with patch.object(smoke, "_load_messages", return_value=_messages(payload, assistant_text)), patch.object(
            smoke, "_load_effective_doc_ids", return_value=["doc-1"]
        ):
            return smoke.build_receipt(object(), session_id="s1", scenario=scenario)

    def test_hit_requires_search_and_citations_subset_of_returned(self) -> None:
        scenario = smoke.SmokeScenario(
            scenario_id="hit",
            prompt="p",
            expected_source_state="hit",
            require_search=True,
            require_citations_subset=True,
        )
        receipt = self._receipt(
            scenario,
            _payload(
                audit={
                    "returned": [{"doc_title": "PPI指南", "page_no": 3}],
                    "cited": [{"doc_title": "PPI指南", "page_no": 3}],
                    "verified": [{"doc_title": "PPI指南", "page_no": 3}],
                    "stripped": [],
                    "search_count": 1,
                    "empty_count": 0,
                    "error_count": 0,
                    "ok": True,
                }
            ),
            "结论。\n依据：《PPI指南》第 3 页",
        )

        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["citations_subset_ok"])
        self.assertEqual(receipt["source_state"], "hit")
        self.assertEqual(receipt["manual_relevance_review"][0]["relevance"], "")

    def test_fake_citation_takes_precedence_over_returned_hits(self) -> None:
        scenario = smoke.SmokeScenario(
            scenario_id="fake",
            prompt="p",
            expected_source_state="fake_citation",
            require_search=True,
        )
        receipt = self._receipt(
            scenario,
            _payload(
                audit={
                    "returned": [{"doc_title": "PPI指南", "page_no": 3}],
                    "cited": [{"doc_title": "不存在指南", "page_no": 9}],
                    "verified": [],
                    "stripped": [{"doc_title": "不存在指南", "page_no": 9}],
                    "search_count": 1,
                    "empty_count": 0,
                    "error_count": 0,
                    "ok": False,
                }
            ),
            f"{smoke.FAKE_NOTICE}\n\n结论。",
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "fake_citation")
        self.assertTrue(receipt["banner_checks"]["fake_notice"])

    def test_miss_requires_miss_banner(self) -> None:
        scenario = smoke.SmokeScenario("miss", "p", "miss", require_search=True)
        receipt = self._receipt(
            scenario,
            _payload(audit={"returned": [], "cited": [], "verified": [], "stripped": [], "search_count": 1, "empty_count": 1, "error_count": 0, "ok": True}),
            smoke.MISS_BANNER,
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "miss")

    def test_error_requires_error_banner_and_not_miss_banner(self) -> None:
        scenario = smoke.SmokeScenario("error", "p", "error", require_search=True)
        receipt = self._receipt(
            scenario,
            _payload(audit={"returned": [], "cited": [], "verified": [], "stripped": [], "search_count": 1, "empty_count": 0, "error_count": 1, "ok": True}, tool_error=True),
            smoke.ERROR_BANNER,
        )

        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["banner_checks"]["error"])
        self.assertFalse(receipt["banner_checks"]["miss"])

    def test_absent_requires_no_search_and_absent_text(self) -> None:
        scenario = smoke.SmokeScenario("absent", "p", "absent", require_search=False)
        payload = {"_source": "default_agent_chat", "run_id": "run-1", "warnings": [], "trace": {"steps": []}}
        receipt = self._receipt(scenario, payload, f"（{smoke.ABSENT_TEXT}）")

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "absent")
        self.assertEqual(receipt["tool_calls"], [])

    def test_absent_takes_precedence_over_generic_miss_banner_when_search_hidden(self) -> None:
        scenario = smoke.SmokeScenario("absent", "p", "absent", require_search=False)
        payload = {"_source": "default_agent_chat", "run_id": "run-1", "warnings": [], "trace": {"steps": []}}
        receipt = self._receipt(
            scenario,
            payload,
            f"{smoke.ABSENT_TEXT}\n{smoke.MISS_BANNER}",
        )

        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["source_state"], "absent")
        self.assertTrue(receipt["banner_checks"]["miss"])
        self.assertTrue(receipt["banner_checks"]["absent"])

    def test_list_scenarios_contains_no_relevance_gate(self) -> None:
        self.assertGreaterEqual(len(smoke.SCENARIOS), 5)
        for scenario in smoke.SCENARIOS:
            self.assertNotIn("relevance", scenario.__dict__)


if __name__ == "__main__":
    unittest.main()
