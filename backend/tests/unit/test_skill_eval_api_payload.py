from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestSkillEvalApiPayload(unittest.TestCase):
    def test_case_update_payload_preserves_explicit_context_null_only(self):
        from app.api.v1.skill_eval import UpdateCaseRequest, _case_update_payload

        payload = UpdateCaseRequest(case_name=None, context_snapshot=None)

        self.assertEqual(_case_update_payload(payload), {"context_snapshot": None})

    def test_case_update_payload_omits_unset_context(self):
        from app.api.v1.skill_eval import UpdateCaseRequest, _case_update_payload

        payload = UpdateCaseRequest(case_name="renamed")

        self.assertEqual(_case_update_payload(payload), {"case_name": "renamed"})


if __name__ == "__main__":
    unittest.main()
