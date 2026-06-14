"""A2.4: EvidenceConvergenceInputError — deferred exception contract.

Phase A only *defines* this exception (a DeepAgentError subclass that carries a
stable error_stage). Runtime capture + write-back of the stage is deferred to A4b.
Pure test: no DB, no settings, no imports beyond the service module.
"""
from __future__ import annotations

import unittest


class TestEvidenceConvergenceInputError(unittest.TestCase):
    def test_carries_stage(self):
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError

        self.assertEqual(
            getattr(EvidenceConvergenceInputError("x"), "error_stage", None),
            "convergence_input_invalid",
        )

    def test_is_deep_agent_error(self):
        from app.services.general_agent_runtime_service import (
            DeepAgentError,
            EvidenceConvergenceInputError,
        )

        self.assertTrue(issubclass(EvidenceConvergenceInputError, DeepAgentError))


if __name__ == "__main__":
    unittest.main()
