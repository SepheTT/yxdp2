import copy
import json
import unittest

from app.services.agent_controlled_excerpt_tool_service import _share_navigation_previews


class NavigationProjectionTests(unittest.TestCase):
    def test_lossless_preview_sharing_keeps_all_handles_and_complete_evidence(self):
        rows = [{"read_ref": ref, "document_id": doc, "document_title": doc,
                 "page_no": 2, "locator": "row-1", "preview": "不建议停药，限指定对象。" * 50,
                 "preview_truncated": True, "read_required": True,
                 "read_kind": kind, "complete_unit": False}
                for ref, doc, kind in [("a", "doc1", "anchor_window"), ("b", "doc1", "exact_unit"),
                                       ("c", "doc2", "exact_unit")]]
        public = {"units": [{"unit_ref": "e", "text": "完整证据：不得删除条件"}],
                  "read_refs": rows, "matches": [rows[1]], "allowed_actions": ["read", "explain", "stop"],
                  "incomplete": {"has_more": True, "absence_inference_allowed": False}}
        before = copy.deepcopy(public)
        result = _share_navigation_previews(public)
        self.assertEqual(before, public)
        self.assertEqual(public["units"], result["units"])
        self.assertEqual(public["allowed_actions"], result["allowed_actions"])
        self.assertEqual(public["incomplete"], result["incomplete"])
        self.assertEqual(["a", "b", "c"], [r["read_ref"] for r in result["read_refs"]])
        for field in ("read_refs", "matches"):
            for old, new in zip(public[field], result[field]):
                restored = dict(new)
                owner = restored.pop("preview_from_read_ref", None)
                if owner:
                    restored["preview"] = next(r["preview"] for r in result["read_refs"] if r["read_ref"] == owner)
                self.assertEqual(old, restored)
        self.assertIn("preview", result["read_refs"][2])  # Same text in another document is independent.
        self.assertLess(len(json.dumps(result)), len(json.dumps(public)))
        self.assertEqual(result, _share_navigation_previews(result))

    def test_missing_or_distinct_previews_are_not_manufactured(self):
        public = {"matches": [{"read_ref": "a"}, {"read_ref": "b", "preview": "明确否定"},
                              {"read_ref": "c", "preview": "明确肯定"}]}
        self.assertEqual(public, _share_navigation_previews(public))

    def test_matches_without_pending_handles_keep_their_preview(self):
        public = {"read_refs": [], "matches": [
            {"read_ref": ref, "document_id": "doc", "preview": "同一导航预览"}
            for ref in ("already-read-a", "already-read-b")
        ]}
        # Consumed handles may no longer be in read_refs. Never emit a dangling
        # preview_from_read_ref pointing into matches instead of read_refs.
        self.assertEqual(public, _share_navigation_previews(public))


if __name__ == "__main__":
    unittest.main()
