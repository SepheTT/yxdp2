"""A3.P: _ecl_active_config — the single ECL-activation predicate.

ECL is active for a run ONLY when the global flag is on AND the skill version declares
evidence_convergence with enabled is True. Everything else (flag off / not declared /
enabled-not-True / malformed / non-dict) → None. This fixes the A2.5 seam, which only
checked isinstance(dict) and would treat {"enabled": false}/{} as active. A3.1 + A4 reuse
this same predicate so kill-switch + per-skill opt-in semantics stay consistent.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


class TestEclActiveConfig(unittest.TestCase):
    def _call(self, *, flag_on, ecl_json):
        from app.services import general_task_service as gts

        with patch.object(
            gts, "get_settings",
            return_value=SimpleNamespace(evidence_convergence_enabled=flag_on),
        ):
            return gts._ecl_active_config({"evidence_convergence_json": ecl_json})

    def test_active_when_flag_on_and_enabled_true(self):
        cfg = self._call(flag_on=True, ecl_json='{"enabled": true, "kb_ref": "k"}')
        self.assertIsInstance(cfg, dict)
        self.assertIs(cfg["enabled"], True)

    def test_inactive_when_enabled_false(self):
        self.assertIsNone(self._call(flag_on=True, ecl_json='{"enabled": false}'))

    def test_inactive_when_empty_dict(self):
        self.assertIsNone(self._call(flag_on=True, ecl_json="{}"))

    def test_inactive_when_flag_off(self):
        self.assertIsNone(self._call(flag_on=False, ecl_json='{"enabled": true}'))

    def test_inactive_when_missing_or_bad(self):
        self.assertIsNone(self._call(flag_on=True, ecl_json=None))
        self.assertIsNone(self._call(flag_on=True, ecl_json="not json{"))
        self.assertIsNone(self._call(flag_on=True, ecl_json='["a"]'))  # non-dict JSON


if __name__ == "__main__":
    unittest.main()
