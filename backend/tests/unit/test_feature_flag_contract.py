from __future__ import annotations

import unittest

from app.api.v1.features import (
    AUDITED_FEATURE_FLAG_KEYS,
    _assert_audited_feature_payload,
)


class TestFeatureFlagAuditContract(unittest.TestCase):
    def _valid_payload(self) -> dict:
        payload = {key: False for key in AUDITED_FEATURE_FLAG_KEYS}
        payload["studio_max_files"] = 8
        return payload

    def test_exact_payload_is_accepted(self) -> None:
        _assert_audited_feature_payload(self._valid_payload())

    def test_unregistered_feature_flag_is_rejected(self) -> None:
        payload = self._valid_payload()
        payload["new_unregistered_flag"] = True
        with self.assertRaisesRegex(RuntimeError, "extra=.*new_unregistered_flag"):
            _assert_audited_feature_payload(payload)

    def test_missing_audited_feature_flag_is_rejected(self) -> None:
        payload = self._valid_payload()
        payload.pop("chat")
        with self.assertRaisesRegex(RuntimeError, "missing=.*chat"):
            _assert_audited_feature_payload(payload)


if __name__ == "__main__":
    unittest.main()
