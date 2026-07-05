from __future__ import annotations

import copy
import unittest

from app.core.database import close_pool, get_conn
from app.core.database_pg import init_pg_tables
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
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

    def _run_asset_mode(
        self,
        state: dict,
        *,
        rules: dict,
        dictionaries: dict,
    ) -> list[dict]:
        fixture = AssetV1aDbFixture()
        rule_prefix = f"asset_golden_{fixture.suffix}__"
        namespaced_rules = _namespace_rules(rules, prefix=rule_prefix)
        try:
            with get_conn() as conn:
                fixture.seed_skill(conn, asset_source_mode="asset", compiled_dsl={"rules": []})
                fixture.seed_asset(conn, rules=namespaced_rules, dictionaries=dictionaries)
                conn.commit()

            asset_state = copy.deepcopy(state)
            asset_state["review_types"] = [PPI_REVIEW_TYPE]
            asset_state["runtime_options"] = {"selected_skill_ids": [fixture.skill_id]}
            with get_conn() as conn:
                loaded = load_skill_version(asset_state, conn)
                result = run_prescription_review_engine(loaded, conn=conn)

            self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
            self.assertFalse((result.get("flags") or {}).get("blocked"), result.get("errors"))
            self.assertIn("asset_rule_source", result)
            return [
                _strip_rule_namespace(item, prefix=rule_prefix)
                for item in (result.get("findings") or [])
            ]
        finally:
            with get_conn() as conn:
                fixture.cleanup(conn)
                conn.commit()

    def test_converter_preserves_full_dictionary_keyset(self) -> None:
        for case_key, state in iter_fixture_states():
            with self.subTest(case=case_key):
                _rules, dictionaries = legacy_ppi_asset_payload_from_state(state)
                self.assertEqual(
                    set(CLINICAL_DICTIONARY_FILES),
                    set(dictionaries),
                )

    def test_asset_mode_matches_legacy_golden_findings(self) -> None:
        for case_key, state in iter_fixture_states():
            with self.subTest(case=case_key):
                legacy_findings, _summary = run_ppi_rule_engine(copy.deepcopy(state))
                rules, dictionaries = legacy_ppi_asset_payload_from_state(state)
                asset_findings = self._run_asset_mode(
                    state,
                    rules=rules,
                    dictionaries=dictionaries,
                )

                self.assertEqual(
                    normalize_findings(legacy_findings),
                    normalize_findings(asset_findings),
                )


if __name__ == "__main__":
    unittest.main()
