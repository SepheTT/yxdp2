from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.knowledge_item_service import source_refs_provenance_complete


ROOT = Path(__file__).resolve().parents[3]
REPAIR_CANDIDATES = ROOT / "tasks/knowledge-asset-v3a1b2-high-value-repair-candidates-2026-07-08.json"
REVIEWER_PACK = ROOT / "tasks/knowledge-asset-v3a1b2-reviewer-pack-post-pilot-2026-07-08.json"
REPAIR_DECISIONS = ROOT / "tasks/knowledge-asset-v3a1b3-repair-review-decisions-2026-07-08.json"
NEEDS_DECISIONS = ROOT / "tasks/knowledge-asset-v3a1b3-needs-revision-decisions-2026-07-08.json"
PATCH_HANDOFF = ROOT / "tasks/knowledge-asset-v3a1b4-source-patch-import-handoff-2026-07-08.md"
CARRYOVER_HANDOFF = ROOT / "tasks/knowledge-asset-v3a1b5-carryover-handoff-2026-07-08.md"


class KnowledgeItemV3a1b3DecisionPackTests(unittest.TestCase):
    def test_repair_decisions_cover_high_value_records_once_and_do_not_write(self) -> None:
        candidates = _load_json(REPAIR_CANDIDATES)
        decisions = _load_json(REPAIR_DECISIONS)

        source_ids = {item["source_record_id"] for item in candidates["items"]}
        decision_ids = {item["source_record_id"] for item in decisions["items"]}

        self.assertEqual(len(candidates["items"]), 11)
        self.assertEqual(source_ids, decision_ids)
        self.assertEqual(decisions["scope"]["record_count"], 11)
        self.assertFalse(decisions["writes_db"])
        self.assertFalse(decisions["source_json_modified"])
        self.assertEqual(decisions["decision_counts"], {"manual_source_required": 7, "patch_candidate": 4})

    def test_repair_patch_candidates_have_complete_owner_remapped_refs(self) -> None:
        decisions = _load_json(REPAIR_DECISIONS)

        patch_items = [item for item in decisions["items"] if item["decision"] == "patch_candidate"]

        self.assertEqual(len(patch_items), 4)
        for item in patch_items:
            refs = item["accepted_source_refs"]
            self.assertTrue(item["owner_ref_rewrite_required"])
            self.assertTrue(source_refs_provenance_complete(refs))
            for ref in refs:
                self.assertEqual(ref["owner_type"], item["item_type_hint"])
                self.assertEqual(ref["owner_id"], item["source_record_id"])

    def test_class_level_dose_fallback_remains_manual_source_required(self) -> None:
        decisions = _load_json(REPAIR_DECISIONS)
        fallback = next(
            item
            for item in decisions["items"]
            if item["source_record_id"] == "dose_table.json:entries:ppi_class_single_dose_pilot_v1"
        )

        self.assertEqual(fallback["decision"], "manual_source_required")
        self.assertEqual(fallback["accepted_source_refs"], [])
        self.assertFalse(fallback["owner_ref_rewrite_required"])

    def test_needs_revision_decisions_cover_pilot_items_and_keep_merge_as_label(self) -> None:
        reviewer_pack = _load_json(REVIEWER_PACK)
        decisions = _load_json(NEEDS_DECISIONS)

        needs_ids = {
            item["source_record_id"]
            for item in reviewer_pack["items"]
            if item.get("review_status") == "needs_revision"
        }
        decision_ids = {item["source_record_id"] for item in decisions["items"]}
        merge_items = [item for item in decisions["items"] if item["decision"] == "merge_candidate"]

        self.assertEqual(len(needs_ids), 6)
        self.assertEqual(needs_ids, decision_ids)
        self.assertEqual(decisions["decision_counts"], {"fix_candidate": 3, "manual_source_required": 2, "merge_candidate": 1})
        self.assertEqual(len(merge_items), 1)
        self.assertTrue(merge_items[0]["survivor_stable_item_key"].startswith("sha256:"))
        self.assertFalse(decisions["writes_db"])
        self.assertFalse(decisions["source_json_modified"])

    def test_handoffs_preserve_patch_and_carryover_red_lines(self) -> None:
        patch_handoff = PATCH_HANDOFF.read_text(encoding="utf-8")
        carryover_handoff = CARRYOVER_HANDOFF.read_text(encoding="utf-8")

        self.assertIn("It is not a source patch", patch_handoff)
        self.assertIn("Patch only records listed as `patch_candidate`", patch_handoff)
        self.assertIn("class-level fallback remains unpatched", patch_handoff)
        self.assertIn("Cross-collection review carryover is a net-new capability", carryover_handoff)
        self.assertIn("`approved -> approved` only when both `item_hash` and `source_refs_hash` are unchanged", carryover_handoff)
        self.assertIn("No source_ref-repair exception is allowed", carryover_handoff)


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
