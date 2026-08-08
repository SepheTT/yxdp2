"""Cross-boundary gate for the Default Agent identity.

The frontend decides whether to *show* 「可使用的外部操作」 from its own copy of
the Default Agent skill id / runtime adapter.  When that copy drifts from
``app/services/default_agent_constants`` the platform Default Agent is offered a
selection the host will always refuse — a false authorization hint.

The shared fixture is the single value both sides read, so this test failing is
the only way the two can disagree.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "frontend"
    / "src"
    / "components"
    / "skill-editor"
    / "__fixtures__"
    / "default-agent-constants.json"
)


class DefaultAgentConstantsFixtureTests(unittest.TestCase):
    def test_fixture_exists(self) -> None:
        self.assertTrue(FIXTURE.is_file(), f"missing cross-boundary fixture: {FIXTURE}")

    def test_fixture_matches_backend_constants(self) -> None:
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(
            payload,
            {
                "DEFAULT_AGENT_RUNTIME_ADAPTER": DEFAULT_AGENT_RUNTIME_ADAPTER,
                "DEFAULT_AGENT_SKILL_ID": DEFAULT_AGENT_SKILL_ID,
            },
        )

    def test_default_agent_is_never_external_operation_eligible(self) -> None:
        from app.services.external_operation_skill_tools import (
            external_operations_runtime_eligible,
        )

        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertFalse(
            external_operations_runtime_eligible(
                execution_profile="general_flexible",
                runtime_mode="default",
                execution_protocol="",
                skill_id=payload["DEFAULT_AGENT_SKILL_ID"],
                runtime_adapter="",
            )
        )
        self.assertFalse(
            external_operations_runtime_eligible(
                execution_profile="general_flexible",
                runtime_mode="default",
                execution_protocol="",
                skill_id="some-other-skill",
                runtime_adapter=payload["DEFAULT_AGENT_RUNTIME_ADAPTER"],
            )
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
