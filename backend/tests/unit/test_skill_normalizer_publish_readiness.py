from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestPublishReadinessRouter(unittest.TestCase):
    def _fetch_sequence(self, rows):
        state = {"idx": 0}

        def _fetch_one(_conn, _query, _params=None):
            idx = state["idx"]
            state["idx"] += 1
            if idx < len(rows):
                return rows[idx]
            return None

        return _fetch_one

    def test_fake_sandbox_source_does_not_approve_readiness(self) -> None:
        from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness

        rows = [
            {"execution_profile": "medical_strict"},
            {"authoring_source": "manual"},
            {
                "sandbox_run_id": "sb1",
                "passed": 1,
                "response_json": '{"source":"chart_studio_auto_pass","warnings":[]}',
            },
        ]
        with patch("app.services.skill_normalizer.publish_readiness.fetch_one", side_effect=self._fetch_sequence(rows)):
            readiness = resolve_publish_readiness(object(), "skill-1", "version-1")

        self.assertEqual(readiness.kind, "sandbox_required")
        self.assertFalse(readiness.approved)
        self.assertEqual(readiness.reason, "fake_sandbox_ignored")

    def test_fake_sandbox_warning_does_not_approve_readiness(self) -> None:
        from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness

        rows = [
            {"execution_profile": "medical_strict"},
            {"authoring_source": "manual"},
            {
                "sandbox_run_id": "sb1",
                "passed": 1,
                "response_json": '{"warnings":["auto_sandbox_from_markdown_import"]}',
            },
        ]
        with patch("app.services.skill_normalizer.publish_readiness.fetch_one", side_effect=self._fetch_sequence(rows)):
            readiness = resolve_publish_readiness(object(), "skill-1", "version-1")

        self.assertFalse(readiness.approved)
        self.assertEqual(readiness.reason, "fake_sandbox_ignored")

    def test_unknown_authoring_source_rejects_without_sandbox_fallback(self) -> None:
        from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness

        rows = [
            {"execution_profile": "medical_strict"},
            {"authoring_source": "seed_script"},
        ]
        with patch("app.services.skill_normalizer.publish_readiness.fetch_one", side_effect=self._fetch_sequence(rows)):
            readiness = resolve_publish_readiness(object(), "skill-1", "version-1")

        self.assertEqual(readiness.kind, "rejected")
        self.assertFalse(readiness.approved)
        self.assertEqual(readiness.reason, "authoring_source_readiness_not_supported")


if __name__ == "__main__":
    unittest.main()
