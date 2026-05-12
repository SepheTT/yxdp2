import json
import unittest
from pathlib import Path

import yaml

from app.skills_runtime.prescription_review_engine.dimensions import (
    PPI_RULE_DIMENSIONS,
    PPI_RULE_DIMENSION_LABELS_ZH,
    PPI_RULE_GROUPS,
    RULE_GROUP_BY_DIMENSION,
    ppi_dimension_label_zh,
    ppi_rule_group_label_zh,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
RUNTIME_DATA_DIR = REPO_ROOT / "backend/app/skills_runtime/prescription_review_engine/data"
PACKAGE_RULE_PACK = REPO_ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/rule_pack.json"


class PpiRuleDimensionGovernanceTests(unittest.TestCase):
    def test_dimension_order_and_labels_are_canonical(self):
        self.assertEqual(
            (
                "indication",
                "drug_selection",
                "duplicate_medication",
                "dose_route_frequency",
                "ddi",
            ),
            PPI_RULE_DIMENSIONS,
        )
        self.assertEqual("适应证评估", ppi_dimension_label_zh("indication"))
        self.assertEqual("相互作用 DDI", ppi_dimension_label_zh("ddi"))
        self.assertEqual("custom_dimension", ppi_dimension_label_zh("custom_dimension"))
        self.assertEqual("未分组", ppi_dimension_label_zh(""))
        self.assertEqual(PPI_RULE_GROUPS, tuple(RULE_GROUP_BY_DIMENSION[dim] for dim in PPI_RULE_DIMENSIONS))
        self.assertEqual(set(PPI_RULE_DIMENSION_LABELS_ZH), set(PPI_RULE_DIMENSIONS))

    def test_rule_group_labels_share_canonical_dimension_language(self):
        self.assertEqual("适应证评估", ppi_rule_group_label_zh("indication_missing"))
        self.assertEqual("用法用量", ppi_rule_group_label_zh("dose_out_of_range"))
        self.assertEqual("unknown_group", ppi_rule_group_label_zh("unknown_group"))

    def test_packaged_rule_pack_declares_exact_five_dimensions(self):
        payload = json.loads(PACKAGE_RULE_PACK.read_text(encoding="utf-8"))
        self.assertEqual(list(PPI_RULE_DIMENSIONS), payload.get("dimensions"))
        coverage = payload.get("known_runtime_gap") or {}
        self.assertEqual(list(PPI_RULE_DIMENSIONS), coverage.get("active_runtime_dimensions"))
        self.assertEqual([], coverage.get("planned_runtime_dimensions"))

    def test_runtime_yaml_rules_use_known_dimensions_and_rule_groups(self):
        seen_dimensions: set[str] = set()
        for path in sorted(RUNTIME_DATA_DIR.glob("ppi_*.yaml")):
            payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for rule in payload.get("rules") or []:
                dimension = str((rule or {}).get("dimension") or "")
                rule_group = str((rule or {}).get("rule_group") or "")
                seen_dimensions.add(dimension)
                self.assertIn(dimension, PPI_RULE_DIMENSIONS, path.name)
                self.assertEqual(RULE_GROUP_BY_DIMENSION[dimension], rule_group, path.name)

        self.assertEqual(set(PPI_RULE_DIMENSIONS), seen_dimensions)


if __name__ == "__main__":
    unittest.main()
