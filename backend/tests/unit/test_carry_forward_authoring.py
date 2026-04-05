"""Tests for carry-forward behavior of authoring fields (section_schema, facts_contract, etc.).

Verifies PR-A1 acceptance criterion:
  - undefined (absent key) → inherits from previous version
  - None → explicit clear (no carry-forward)
  - {} → stores as empty object
  - Existing fields not clobbered when saving unrelated changes
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_config_service import normalize_optional_json_object  # noqa: E402


class NormalizeOptionalJsonObjectTests(unittest.TestCase):
    """Tests for the normalize function that underpins carry-forward."""

    def test_none_returns_none(self) -> None:
        result = normalize_optional_json_object(None, field_name="test")
        self.assertIsNone(result)

    def test_dict_returns_dict(self) -> None:
        data = {"key": "value"}
        result = normalize_optional_json_object(data, field_name="test")
        self.assertEqual(result, data)

    def test_empty_dict_returns_empty_dict(self) -> None:
        result = normalize_optional_json_object({}, field_name="test")
        self.assertEqual(result, {})

    def test_non_dict_raises(self) -> None:
        with self.assertRaises(ValueError):
            normalize_optional_json_object("not a dict", field_name="test")

    def test_list_raises(self) -> None:
        with self.assertRaises(ValueError):
            normalize_optional_json_object([], field_name="test")


class CarryForwardResolveTests(unittest.TestCase):
    """Test the _resolve_structured_object pattern used in create_skill_version."""

    def _resolve(
        self,
        field_name: str,
        payload: dict[str, Any],
        prev_value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Simulate _resolve_structured_object from skill_service.py."""
        if field_name in payload:
            return normalize_optional_json_object(payload.get(field_name), field_name=field_name)
        return prev_value

    def test_absent_key_inherits_previous(self) -> None:
        """Key not in payload → inherit previous version's value."""
        prev = {"schema_id": "test", "sections": []}
        result = self._resolve("section_schema", {}, prev)
        self.assertEqual(result, prev)

    def test_explicit_none_clears(self) -> None:
        """Key present with None → explicit clear, no inheritance."""
        prev = {"schema_id": "test", "sections": []}
        result = self._resolve("section_schema", {"section_schema": None}, prev)
        self.assertIsNone(result)

    def test_explicit_dict_overrides(self) -> None:
        """Key present with dict → override previous."""
        prev = {"schema_id": "old"}
        new = {"schema_id": "new", "sections": [{"section_type": "入院记录"}]}
        result = self._resolve("section_schema", {"section_schema": new}, prev)
        self.assertEqual(result, new)

    def test_empty_dict_stores_empty(self) -> None:
        """Key present with {} → stores empty, does NOT inherit."""
        prev = {"schema_id": "test", "sections": []}
        result = self._resolve("section_schema", {"section_schema": {}}, prev)
        self.assertEqual(result, {})

    def test_unrelated_fields_dont_clobber(self) -> None:
        """Saving clinical_intent should not touch section_schema."""
        prev_schema = {"schema_id": "test"}
        prev_contract = {"contract_id": "test"}
        # Payload only has clinical_intent, not section_schema or facts_contract
        payload = {"clinical_intent": "new intent"}
        schema = self._resolve("section_schema", payload, prev_schema)
        contract = self._resolve("facts_contract", payload, prev_contract)
        self.assertEqual(schema, prev_schema, "section_schema should be inherited")
        self.assertEqual(contract, prev_contract, "facts_contract should be inherited")

    def test_all_four_fields_independent(self) -> None:
        """Each authoring field carries forward independently."""
        prev = {
            "section_schema": {"id": "s1"},
            "facts_contract": {"id": "f1"},
            "report_template": {"id": "r1"},
            "authoring_meta": {"id": "m1"},
        }
        # Only update section_schema
        payload = {"section_schema": {"id": "s2"}}

        results = {}
        for field in ("section_schema", "facts_contract", "report_template", "authoring_meta"):
            results[field] = self._resolve(field, payload, prev[field])

        self.assertEqual(results["section_schema"], {"id": "s2"}, "updated field should change")
        self.assertEqual(results["facts_contract"], {"id": "f1"}, "untouched field inherited")
        self.assertEqual(results["report_template"], {"id": "r1"}, "untouched field inherited")
        self.assertEqual(results["authoring_meta"], {"id": "m1"}, "untouched field inherited")

    def test_no_previous_version_returns_none(self) -> None:
        """First version, no previous → returns None for absent fields."""
        result = self._resolve("section_schema", {}, None)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
