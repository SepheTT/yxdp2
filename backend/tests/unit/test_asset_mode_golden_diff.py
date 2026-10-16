from __future__ import annotations

import copy
import unittest

from app.core.database import close_pool, get_conn
from app.core.database_pg import init_pg_tables
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    AssetV1aDbFixture,
    legacy_ppi_asset_payload_from_state,
)
from backend.tests.support.golden_utils import iter_fixture_states, normalize_findings


def _namespace_rules(
    rules: dict[str, dict],
    *,
    prefix: str,
) -> dict[str, dict]:
    namespaced: dict[str, dict] = {}
    for rule_id, rule_card in rules.items():
        namespaced_rule_id = f"{prefix}{rule_id}"
        copied = copy.deepcopy(rule_card)
        copied["rule_id"] = namespaced_rule_id
        if "id" in copied:
            copied["id"] = namespaced_rule_id
        namespaced[namespaced_rule_id] = copied
    return namespaced


def _strip_rule_namespace(value, *, prefix: str):
    if isinstance(value, dict):
        return {
            key: _strip_rule_namespace(item, prefix=prefix)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_strip_rule_namespace(item, prefix=prefix) for item in value]
    if isinstance(value, str):
        return value.replace(prefix, "")
    return value


class AssetModeGoldenDiffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()


    def test_converter_preserves_full_dictionary_keyset(self) -> None:
        for case_key, state in iter_fixture_states():
            with self.subTest(case=case_key):
                _rules, dictionaries = legacy_ppi_asset_payload_from_state(state)
                self.assertEqual(
                    set(CLINICAL_DICTIONARY_FILES),
                    set(dictionaries),
                )



if __name__ == "__main__":
    unittest.main()
