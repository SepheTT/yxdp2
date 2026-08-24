from __future__ import annotations

import argparse
import unittest
from types import SimpleNamespace

from scripts.qualify_document_rag_answerability import (
    _profile,
    _run_live_qualification,
)


def _args() -> argparse.Namespace:
    return argparse.Namespace(
        transport="native_json_schema",
        thinking_mode="disabled",
        thinking_transport=["top_level_enable_thinking"],
        total_budget_seconds=30,
        max_tokens=512,
    )


def _prepared() -> list[dict]:
    return [
        {
            "case_id": f"case-{index}",
            "question": f"question-{index}",
            "question_hash": f"question-hash-{index}",
            "gold_chunk_id": f"chunk-{index}",
            "candidates": [
                {
                    "candidate_id": f"candidate-{index}",
                    "chunk_id": f"chunk-{index}",
                    "evidence_tier": "source_document",
                    "text": f"text-{index}",
                }
            ],
            "snapshot": {
                "model_visible_snapshot_hash": f"snapshot-{index}",
                "candidate_snapshot_hash": f"candidates-{index}",
            },
        }
        for index in range(6)
    ]


class _Session:
    def __init__(self, *, http_call_count: int = 1) -> None:
        self.http_call_count = http_call_count
        self.interface_retries_used = max(0, http_call_count - 1)
        self.attempts: list[dict] = []


class DocumentRagAnswerabilityQualificationTests(unittest.TestCase):
    def test_live_profile_has_one_attempt(self) -> None:
        self.assertEqual(_profile(_args()).max_attempts, 1)

    def test_six_cases_twice_use_exactly_twelve_runs_and_http_calls(self) -> None:
        sessions: list[_Session] = []

        def session_factory(**kwargs):
            self.assertEqual(kwargs["model_call_budget"], 1)
            session = _Session()
            sessions.append(session)
            return session

        def assess_fn(*, candidates, **_kwargs):
            selected = candidates[0]
            return (
                {
                    "answerability": "direct",
                    "selected_candidate_ids": [selected["candidate_id"]],
                },
                {
                    "schema_success": True,
                    "host_validation_success": True,
                    "answerability_elapsed_ms": 100,
                },
            )

        results, http_calls = _run_live_qualification(
            prepared=_prepared(),
            profile=_profile(_args()),
            resolved=SimpleNamespace(),
            max_http_calls=12,
            session_factory=session_factory,
            assess_fn=assess_fn,
        )

        self.assertEqual(len(results), 12)
        self.assertEqual(len(sessions), 12)
        self.assertEqual(http_calls, 12)
        self.assertTrue(all(row["status"] == "executed" for row in results))
        self.assertTrue(all(row["interface_retries"] == 0 for row in results))

    def test_budget_overrun_is_explicit_instead_of_shortening_results(self) -> None:
        def session_factory(**_kwargs):
            return _Session(http_call_count=2)

        def assess_fn(**_kwargs):
            return (
                {"answerability": "none", "selected_candidate_ids": []},
                {
                    "schema_success": True,
                    "host_validation_success": True,
                    "answerability_elapsed_ms": 100,
                },
            )

        results, http_calls = _run_live_qualification(
            prepared=_prepared(),
            profile=_profile(_args()),
            resolved=SimpleNamespace(),
            max_http_calls=12,
            session_factory=session_factory,
            assess_fn=assess_fn,
        )

        self.assertEqual(len(results), 12)
        self.assertEqual(http_calls, 12)
        self.assertEqual(
            sum(row["status"] == "not_executed" for row in results),
            6,
        )
        self.assertTrue(
            all(
                row["not_executed_reason"] == "http_attempt_cap_exhausted"
                for row in results
                if row["status"] == "not_executed"
            )
        )


if __name__ == "__main__":
    unittest.main()
